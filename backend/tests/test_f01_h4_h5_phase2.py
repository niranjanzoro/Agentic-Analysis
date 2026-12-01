from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import jwt
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.mcp_client import StreamableHTTPMCPClient
from app.api.routes import router
from app.contracts.security import Policy, Role, User
from app.dependencies import get_authorization_service, get_current_user, get_mcp_data_service
from app.security import PolicyAuthorizationService


class PrincipalCapturingMCPService:
    def __init__(self) -> None:
        self.principals: list[tuple[str, Any]] = []

    async def applications(self, server_id: str, *, principal: Any = None) -> dict[str, Any]:
        self.principals.append(("applications", principal))
        return {"applications": [{"id": "hr-db"}]}

    async def capabilities(self, server_id: str, application_id: str, *, principal: Any = None) -> dict[str, Any]:
        self.principals.append(("capabilities", principal))
        return {"capabilities": []}

    async def schema(self, server_id: str, application_id: str, *, principal: Any = None) -> dict[str, Any]:
        self.principals.append(("schema", principal))
        return {
            "objects": [
                {
                    "id": "employees",
                    "columns": [{"id": "name"}, {"id": "salary"}],
                },
                {
                    "id": "audit_logs",
                    "columns": [{"id": "event"}],
                },
            ]
        }

    async def table(self, server_id: str, application_id: str, table_id: str, *, principal: Any = None) -> dict[str, Any]:
        self.principals.append(("table", principal))
        return {"table": {"id": table_id}}

    async def columns(self, server_id: str, application_id: str, table_id: str, *, principal: Any = None) -> dict[str, Any]:
        self.principals.append(("columns", principal))
        return {"columns": [{"id": "name"}, {"id": "salary"}]}

    async def relationships(self, server_id: str, application_id: str, table_id: str | None = None, *, principal: Any = None) -> dict[str, Any]:
        self.principals.append(("relationships", principal))
        return {"relationships": []}


def test_metadata_routes_forward_principal_and_filter_unauthorized_tables_and_columns() -> None:
    spy = PrincipalCapturingMCPService()
    policies = [
        Policy.model_validate(
            {
                "policy_id": "allow-meta",
                "effect": "allow",
                "subjects": {"role_ids": ["analyst"]},
                "actions": ["data.discover_applications", "data.read_metadata"],
                "resource": {"resource_type": "*"},
            }
        ),
        Policy.model_validate(
            {
                "policy_id": "deny-audit-table",
                "effect": "deny",
                "subjects": {"role_ids": ["analyst"]},
                "actions": ["data.read_metadata"],
                "resource": {"resource_type": "application", "entity_ids": ["audit_logs"]},
            }
        ),
        Policy.model_validate(
            {
                "policy_id": "deny-salary-col",
                "effect": "deny",
                "subjects": {"role_ids": ["analyst"]},
                "actions": ["data.read_metadata"],
                "resource": {
                    "resource_type": "application",
                    "entity_ids": ["employees"],
                    "field_ids": ["employees.salary"],
                },
            }
        ),
    ]
    user = User(user_id="alice", tenant_id="tenant-alpha", roles=[Role(role_id="analyst")])
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_authorization_service] = lambda: PolicyAuthorizationService(policies)
    app.dependency_overrides[get_mcp_data_service] = lambda: spy
    client = TestClient(app)

    assert client.get("/data/srv-1/applications").status_code == 200
    assert client.get("/data/srv-1/applications/hr-db/capabilities").status_code == 200
    schema_resp = client.get("/data/srv-1/applications/hr-db/schema")
    assert schema_resp.status_code == 200
    objects = schema_resp.json()["objects"]
    assert [o["id"] for o in objects] == ["employees"]
    assert [c["id"] for c in objects[0]["columns"]] == ["name"]

    assert client.get("/data/srv-1/applications/hr-db/tables/employees").status_code == 200
    cols_resp = client.get("/data/srv-1/applications/hr-db/tables/employees/columns")
    assert cols_resp.status_code == 200
    assert [c["id"] for c in cols_resp.json()["columns"]] == ["name"]
    assert client.get("/data/srv-1/applications/hr-db/relationships").status_code == 200

    assert len(spy.principals) == 6
    for _op, p in spy.principals:
        assert p is not None
        assert p["user_id"] == "alice"
        assert p["tenant_id"] == "tenant-alpha"


def test_concurrent_clients_isolate_principals_and_tenants() -> None:
    key = "a-32-byte-signing-key-for-testing!!"

    def mint_for(user_id: str, tenant_id: str) -> tuple[str, str]:
        client = StreamableHTTPMCPClient(
            "http://demo-mcp-crm:8090/mcp",
            service_token="svc",
            context_signing_key=key,
            context_algorithm="HS256",
            context_audience="demo-crm",
            principal={"user_id": user_id, "tenant_id": tenant_id},
        )
        headers = client._headers()
        claims = jwt.decode(
            headers["X-MCP-User-Context"],
            key,
            algorithms=["HS256"],
            audience="demo-crm",
            issuer="analytics-backend",
        )
        return claims["sub"], claims["tenant_id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [
            pool.submit(mint_for, f"user-{i}", f"tenant-{i % 2}")
            for i in range(12)
        ]
        results = [f.result() for f in futures]
    for i, (sub, tenant) in enumerate(results):
        assert sub == f"user-{i}"
        assert tenant == f"tenant-{i % 2}"
