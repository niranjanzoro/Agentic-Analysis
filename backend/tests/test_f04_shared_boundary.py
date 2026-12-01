from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router
from app.contracts.security import Policy, Role, User
from app.dependencies import get_authorization_service, get_current_user, get_mcp_data_service
from app.security import PolicyAuthorizationService


class SpyMCPService:
    def __init__(self) -> None:
        self.queries: list[tuple[str, str, str, dict[str, Any], int | None]] = []

    async def applications(self, server_id: str, *, principal: Any = None) -> dict[str, Any]:
        return {"applications": [{"id": "sales-db", "query_dialect": "mysql"}]}

    async def schema(self, server_id: str, application_id: str, *, principal: Any = None) -> dict[str, Any]:
        return {
            "objects": [
                {"id": "orders", "columns": [{"id": "id"}, {"id": "amount"}, {"id": "secret_margin"}]}
            ]
        }

    async def query(
        self,
        server_id: str,
        application_id: str,
        statement: str,
        parameters: dict[str, Any],
        limit: int | None,
        *,
        principal: Any = None,
    ) -> dict[str, Any]:
        self.queries.append((server_id, application_id, statement, dict(parameters), limit))
        return {"ok": True, "columns": [{"id": "id"}], "rows": [{"id": 1}], "row_count": 1, "truncated": False}


def _client(spy: SpyMCPService, policies: list[Policy], user: User) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_authorization_service] = lambda: PolicyAuthorizationService(policies)
    app.dependency_overrides[get_mcp_data_service] = lambda: spy
    return TestClient(app)


def test_direct_query_api_rejects_non_select_before_reaching_mcp() -> None:
    spy = SpyMCPService()
    policies = [
        Policy.model_validate(
            {
                "policy_id": "allow-query",
                "effect": "allow",
                "subjects": {"role_ids": ["analyst"]},
                "actions": ["data.execute_query"],
                "resource": {"resource_type": "application", "application_id": "sales-db"},
            }
        )
    ]
    user = User(user_id="u1", tenant_id="t1", roles=[Role(role_id="analyst")])
    client = _client(spy, policies, user)
    response = client.post(
        "/data/srv-1/applications/sales-db/query",
        json={"statement": "DELETE FROM orders", "parameters": {}, "limit": 10},
    )
    assert response.status_code == 422
    assert spy.queries == []


def test_direct_query_api_enforces_column_deny_and_row_filters() -> None:
    spy = SpyMCPService()
    policies = [
        Policy.model_validate(
            {
                "policy_id": "allow-query",
                "effect": "allow",
                "subjects": {"role_ids": ["analyst"]},
                "actions": ["data.execute_query"],
                "resource": {
                    "resource_type": "application",
                    "application_id": "sales-db",
                    "row_filters": {"orders": {"tenant_id": "$user.tenant_id"}},
                },
            }
        ),
        Policy.model_validate(
            {
                "policy_id": "deny-secret",
                "effect": "deny",
                "subjects": {"role_ids": ["analyst"]},
                "actions": ["data.execute_query"],
                "resource": {
                    "resource_type": "application",
                    "application_id": "sales-db",
                    "field_ids": ["orders.secret_margin"],
                },
            }
        ),
    ]
    user = User(user_id="u1", tenant_id="tenant-x", roles=[Role(role_id="analyst")])
    client = _client(spy, policies, user)

    denied = client.post(
        "/data/srv-1/applications/sales-db/query",
        json={"statement": "SELECT secret_margin FROM orders LIMIT 5", "parameters": {}, "limit": 5},
    )
    assert denied.status_code == 403
    assert spy.queries == []

    allowed = client.post(
        "/data/srv-1/applications/sales-db/query",
        json={"statement": "SELECT amount FROM orders LIMIT 5", "parameters": {}, "limit": 5},
    )
    assert allowed.status_code == 200
    assert len(spy.queries) == 1
    _srv, _app, stmt, params, _lim = spy.queries[0]
    assert "tenant_id" in stmt
    assert params.get("_rls_0") == "tenant-x"
