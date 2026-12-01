from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

import data_access as data_access_module
from data_access import (
    ConnectorSettings,
    DataAccessError,
    ReflectedMySQLAccess,
    load_source_access,
)
from server import build_server


class FixtureAccess:
    def __init__(self) -> None:
        self.sources = {
            "source-alpha": {
                "objects": [{"id": "orbital_samples", "columns": [{"id": "sample_key", "type": "INTEGER"}]}],
                "relationships": [
                    {
                        "table_id": "orbital_samples",
                        "constrained_columns": ["batch_ref"],
                        "referred_table": "celestial_batches",
                        "referred_columns": ["batch_key"],
                    }
                ],
            },
            "source-beta": {
                "objects": [{"id": "clinic_visits", "columns": [{"id": "visit_code", "type": "VARCHAR"}]}],
                "relationships": [],
            },
        }
        self.events: list[str] = []

    def list_applications(self) -> dict[str, Any]:
        return {"ok": True, "applications": [{"id": name, "kind": "test"} for name in self.sources]}

    def list_capabilities(self, application_id: str) -> dict[str, Any]:
        return {"ok": True, "capabilities": [{"id": "query.read", "read_only": True}]}

    def discover_schema(self, application_id: str) -> dict[str, Any]:
        return {"ok": True, **self.sources[application_id]}

    def get_table_metadata(self, application_id: str, table_id: str) -> dict[str, Any]:
        values = [item for item in self.sources[application_id]["objects"] if item["id"] == table_id]
        return {"ok": True, "table": values[0]}

    def get_column_metadata(self, application_id: str, table_id: str) -> dict[str, Any]:
        return self.get_table_metadata(application_id, table_id)["table"] | {"ok": True}

    def get_relationship_metadata(self, application_id: str, table_id: str | None = None) -> dict[str, Any]:
        return {"ok": True, "relationships": self.sources[application_id]["relationships"]}

    def execute_query(self, application_id: str, query: str, parameters: dict[str, Any] | None, limit: int) -> dict[str, Any]:
        self.events.append("validate")
        if not query.lstrip().lower().startswith("select"):
            raise DataAccessError("read_only_violation", "Only read-only statements are accepted.")
        self.events.append("execute")
        return {"ok": True, "rows": [], "application_id": application_id, "limit": limit}


class ConfiguredFixtureAccess(FixtureAccess):
    def __init__(self, settings: ConnectorSettings) -> None:
        super().__init__()
        self.settings = settings


def _call(server, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    async def run() -> dict[str, Any]:
        async with create_connected_server_and_client_session(server) as session:
            result = await session.call_tool(tool_name, arguments or {})
            text_blocks = [item.text for item in result.content if getattr(item, "type", None) == "text"]
            return json.loads(text_blocks[0]) if text_blocks else getattr(result, "structuredContent", {})

    return asyncio.run(run())


def test_same_mcp_interface_discovers_different_schemas_dynamically() -> None:
    access = FixtureAccess()
    server = build_server(access, ConnectorSettings(mcp_allowed_hosts="localhost:8090", mcp_require_auth=False, mcp_require_user_context=False))
    alpha = _call(server, "discover_schema", {"application_id": "source-alpha"})
    beta = _call(server, "discover_schema", {"application_id": "source-beta"})
    assert alpha["objects"][0]["id"] == "orbital_samples"
    assert beta["objects"][0]["id"] == "clinic_visits"
    assert alpha["objects"][0]["columns"][0]["id"] == "sample_key"
    assert beta["objects"][0]["columns"][0]["id"] == "visit_code"


def test_source_access_implementation_is_loaded_from_configuration(monkeypatch) -> None:
    class ProviderModule:
        ConfiguredFixtureAccess = ConfiguredFixtureAccess

    monkeypatch.setattr(data_access_module, "import_module", lambda _name: ProviderModule)
    settings = ConnectorSettings(source_access_provider="configured_adapter:ConfiguredFixtureAccess")
    access = load_source_access(settings)
    assert isinstance(access, ConfiguredFixtureAccess)
    assert access.settings.source_access_provider == "configured_adapter:ConfiguredFixtureAccess"


def test_application_and_capability_discovery_are_server_provided() -> None:
    access = FixtureAccess()
    server = build_server(access, ConnectorSettings(mcp_allowed_hosts="localhost:8090", mcp_require_auth=False, mcp_require_user_context=False))
    assert [item["id"] for item in _call(server, "list_applications")["applications"]] == ["source-alpha", "source-beta"]
    assert _call(server, "list_capabilities", {"application_id": "source-beta"})["capabilities"][0]["id"] == "query.read"


def test_application_metadata_advertises_connector_query_dialect() -> None:
    access = ReflectedMySQLAccess(
        ConnectorSettings(
            demo_databases="source-alpha",
            query_dialect="configured-dialect",
        )
    )
    assert access.list_applications()["applications"][0]["query_dialect"] == "configured-dialect"


def test_mcp_table_column_and_relationship_metadata_come_from_access_provider() -> None:
    server = build_server(FixtureAccess(), ConnectorSettings(mcp_allowed_hosts="localhost:8090", mcp_require_auth=False, mcp_require_user_context=False))
    table = _call(server, "get_table_metadata", {"application_id": "source-alpha", "table_id": "orbital_samples"})
    columns = _call(server, "get_column_metadata", {"application_id": "source-beta", "table_id": "clinic_visits"})
    relationships = _call(server, "get_relationship_metadata", {"application_id": "source-alpha"})
    assert table["table"]["columns"][0]["id"] == "sample_key"
    assert columns["columns"][0]["id"] == "visit_code"
    assert relationships["relationships"][0]["referred_table"] == "celestial_batches"


def test_query_execution_runs_validation_before_execution() -> None:
    access = FixtureAccess()
    server = build_server(access, ConnectorSettings(mcp_allowed_hosts="localhost:8090", mcp_require_auth=False, mcp_require_user_context=False))
    response = _call(
        server,
        "execute_query",
        {"application_id": "source-alpha", "query": "SELECT *", "parameters": {}, "limit": 5},
    )
    assert response["ok"] is True
    assert access.events == ["validate", "execute"]


def test_invalid_query_returns_structured_error_and_never_executes() -> None:
    access = FixtureAccess()
    server = build_server(access, ConnectorSettings(mcp_allowed_hosts="localhost:8090", mcp_require_auth=False, mcp_require_user_context=False))
    response = _call(
        server,
        "execute_query",
        {"application_id": "source-alpha", "query": "DELETE FROM orbital_samples", "parameters": {}, "limit": 5},
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "read_only_violation"
    assert access.events == ["validate"]


def test_core_source_does_not_contain_demo_object_identifiers() -> None:
    root = Path(__file__).resolve().parents[2]
    roots = (root / "backend" / "app", root / "frontend" / "src", root / "shared" / "contracts")
    tokens = (
        "demo_crm", "demo_erp", "demo_hrms",
        "accounts", "contacts", "opportunities", "account_id", "account_name", "industry", "region",
        "contact_id", "full_name", "role_title", "opportunity_id", "opportunity_name", "stage",
        "estimated_value", "probability", "target_close_date", "created_at",
        "suppliers", "supplier_id", "supplier_name", "country_code", "rating", "inventory_items",
        "item_id", "item_code", "item_description", "unit_cost", "reorder_threshold", "quantity_on_hand",
        "purchase_orders", "purchase_order_id", "order_date", "expected_date", "purchase_order_lines",
        "line_id", "unit_price", "org_units", "org_unit_id", "unit_name", "cost_center", "workers",
            "worker_id", "manager_id", "work_email", "employment_type", "hire_date",
        "annual_compensation", "absence_records", "absence_id", "absence_type", "start_date",
        "end_date", "approval_state",
    )
    files = [path for folder in roots for path in folder.rglob("*") if path.is_file() and path.suffix in {".py", ".ts", ".tsx", ".json"}]
    found = [(str(path), token) for path in files for token in tokens if token in path.read_text(encoding="utf-8")]
    assert found == []


def test_query_parser_rejects_non_select_before_database_access() -> None:
    access = ReflectedMySQLAccess(ConnectorSettings(demo_databases="arbitrary-source"))
    access._engine = lambda _application_id: pytest.fail("database accessed before statement validation")  # type: ignore[method-assign]
    with pytest.raises(DataAccessError, match="Only read-only SELECT"):
        access.validate_query("arbitrary-source", "DROP TABLE any_object", 10)


def test_query_parser_uses_discovered_objects_and_enforces_a_limit() -> None:
    access = ReflectedMySQLAccess(ConnectorSettings(demo_databases="configured-source", demo_max_rows=8))
    access._engine = lambda _application_id: object()  # type: ignore[method-assign]
    access._tables = lambda _application_id: ["measurements"]  # type: ignore[method-assign]
    _engine, query, limit = access.validate_query("configured-source", "SELECT * FROM measurements", 500)
    assert "measurements" in query
    assert limit == 8
    with pytest.raises(DataAccessError, match="absent from discovered metadata"):
        access.validate_query("configured-source", "SELECT * FROM missing_object", 5)
    with pytest.raises(DataAccessError, match="disallowed by execution policy"):
        access.validate_query("configured-source", "SELECT SLEEP(30)", 5)


def test_database_execute_path_validates_before_explain_or_execution() -> None:
    access = ReflectedMySQLAccess(ConnectorSettings(demo_databases="configured-source"))
    order: list[str] = []

    class FakeResult:
        def all(self) -> list[Any]:
            return []

        def mappings(self) -> FakeResult:
            return self

        def __iter__(self):
            return iter(())

        def keys(self) -> list[str]:
            return ["value"]

    class FakeConnection:
        def __enter__(self) -> FakeConnection:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def execute(self, statement: Any, _parameters: Any = None) -> FakeResult:
            statement_text = str(statement)
            if statement_text.startswith("SET SESSION"):
                return FakeResult()
            if statement_text.startswith("EXPLAIN"):
                assert order == ["validated"]
                order.append("explained")
            else:
                assert order == ["validated", "explained"]
                order.append("executed")
            return FakeResult()

    class FakeEngine:
        def connect(self) -> FakeConnection:
            return FakeConnection()

    def validate(_application_id: str, _query: str, _limit: int) -> tuple[FakeEngine, str, int]:
        order.append("validated")
        return FakeEngine(), "SELECT 1 LIMIT 2", 2

    access.validate_query = validate  # type: ignore[method-assign]
    result = access.execute_query("configured-source", "SELECT 1", {}, 2)
    assert result["ok"] is True
    assert order == ["validated", "explained", "executed"]
