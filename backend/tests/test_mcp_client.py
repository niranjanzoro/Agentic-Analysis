import asyncio
from collections.abc import Mapping, Sequence
from typing import Any

from app.adapters.mcp_client import MCPDataCatalog


class DynamicServerClient:
    def __init__(self, objects: list[str]) -> None:
        self.objects = objects
        self.calls: list[tuple[str, Mapping[str, Any]]] = []
        self.tools = [
            {"id": name, "input_schema": {"type": "object"}}
            for name in (
                "list_applications",
                "list_capabilities",
                "discover_schema",
                "get_table_metadata",
                "get_column_metadata",
                "get_relationship_metadata",
                "execute_query",
            )
        ]

    async def discover_tools(self) -> Sequence[Mapping[str, Any]]:
        return self.tools

    async def invoke(self, capability_id: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        self.calls.append((capability_id, arguments))
        if capability_id == "discover_schema":
            return {"objects": [{"id": name} for name in self.objects]}
        return {"ok": True}


def test_same_core_catalog_consumes_unrelated_runtime_schemas() -> None:
    async def run() -> tuple[Mapping[str, Any], Mapping[str, Any]]:
        one = DynamicServerClient(["stellar_observations", "sensor_readings"])
        two = DynamicServerClient(["grant_cycles", "review_events", "regions"])
        first = await MCPDataCatalog(one).schema("source-one")
        second = await MCPDataCatalog(two).schema("source-two")
        return first, second

    first, second = asyncio.run(run())
    assert [item["id"] for item in first["objects"]] == ["stellar_observations", "sensor_readings"]
    assert [item["id"] for item in second["objects"]] == ["grant_cycles", "review_events", "regions"]


def test_client_forwards_identifiers_without_schema_mapping() -> None:
    async def run() -> tuple[DynamicServerClient, Mapping[str, Any]]:
        client = DynamicServerClient([])
        result = await MCPDataCatalog(client).table("arbitrary-source", "arbitrary-object")
        return client, result

    client, _ = asyncio.run(run())
    assert client.calls == [("get_table_metadata", {"application_id": "arbitrary-source", "table_id": "arbitrary-object"})]


def test_streamable_http_client_attaches_service_token_and_signed_user_context() -> None:
    import jwt

    from app.adapters.mcp_client import StreamableHTTPMCPClient

    signing_key = "test-signing-key-32-bytes-minimum!"
    principal = {
        "user_id": "user-42",
        "tenant_id": "tenant-alpha",
        "roles": [{"role_id": "analyst", "permissions": [{"permission_id": "analytics.read_query"}]}],
        "permissions": [{"permission_id": "data.read_metadata"}],
        "attributes": {},
    }
    client = StreamableHTTPMCPClient(
        "http://demo-mcp-crm:8090/mcp",
        service_token="svc-secret",
        context_signing_key=signing_key,
        context_issuer="analytics-backend",
        context_audience="demonstration-crm",
        principal=principal,
    )
    headers = client._headers()
    assert headers["Authorization"] == "Bearer svc-secret"
    claims = jwt.decode(
        headers["X-MCP-User-Context"],
        signing_key,
        algorithms=["HS256"],
        audience="demonstration-crm",
        issuer="analytics-backend",
    )
    assert claims["sub"] == "user-42"
    assert claims["tenant_id"] == "tenant-alpha"
    assert claims["roles"] == ["analyst"]
    assert set(claims["permissions"]) == {"analytics.read_query", "data.read_metadata"}
