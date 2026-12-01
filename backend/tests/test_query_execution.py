import asyncio
from collections.abc import Mapping
from typing import Any

import pytest

from app.contracts.query_plan import ValidatedQuery
from app.services.query_execution import QueryExecutionError, QueryExecutionService


class Catalog:
    def __init__(self, result: Mapping[str, Any] | Exception) -> None:
        self.result = result
        self.calls: list[tuple[str, str, Mapping[str, Any], int]] = []

    async def query(
        self, application_id: str, statement: str, parameters: Mapping[str, Any], limit: int
    ):
        self.calls.append((application_id, statement, parameters, limit))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class Audit:
    def __init__(self) -> None:
        self.events: list[Mapping[str, Any]] = []

    def record(self, event: Mapping[str, Any]) -> None:
        self.events.append(event)


def _query(limit: int = 2) -> ValidatedQuery:
    return ValidatedQuery(
        server_id="runtime-source",
        application_id="runtime-catalog",
        statement="SELECT opaque_field FROM opaque_entity LIMIT 2",
        parameters={"p0": "private-value"},
        limit=limit,
        validation_id="validation-token",
    )


@pytest.mark.parametrize(
    ("result", "expected_columns", "expected_rows"),
    [
        (
            {"fields": [{"id": "signal"}, {"id": "observed_at"}], "rows": [[4.2, "2025-01-01"]]},
            [{"id": "signal"}, {"id": "observed_at"}],
            [{"signal": 4.2, "observed_at": "2025-01-01"}],
        ),
        (
            {"columns": ["reading", "station"], "rows": [{"reading": 8, "station": "n-4"}]},
            ["reading", "station"],
            [{"reading": 8, "station": "n-4"}],
        ),
        (
            {"rows": [{"dimension": "north", "measurement": 9}], "next_cursor": "opaque-cursor"},
            [{"id": "dimension"}, {"id": "measurement"}],
            [{"dimension": "north", "measurement": 9}],
        ),
    ],
)
def test_normalizes_different_runtime_result_shapes(
    result, expected_columns, expected_rows
) -> None:
    async def run():
        audit = Audit()
        catalog = Catalog(result)
        service = QueryExecutionService(catalog, timeout_seconds=1, max_rows=2, audit_logger=audit)
        normalized = await service.execute(_query())
        return catalog, audit, normalized

    catalog, audit, normalized = asyncio.run(run())
    assert normalized.columns == expected_columns
    assert normalized.rows == expected_rows
    assert set(normalized.model_dump()) == {"columns", "rows", "metadata", "execution_time_ms"}
    assert normalized.execution_time_ms >= 0
    assert catalog.calls[0][3] == 2
    assert audit.events[0]["outcome"] == "success"
    assert "private-value" not in str(audit.events)


def test_empty_results_are_normalized_and_row_limit_is_enforced() -> None:
    async def run():
        catalog = Catalog({"columns": ["value"], "rows": [[1], [2], [3]]})
        service = QueryExecutionService(catalog, timeout_seconds=1, max_rows=2)
        return await service.execute(_query(limit=9))

    result = asyncio.run(run())
    assert result.rows == [{"value": 1}, {"value": 2}]
    assert result.metadata["truncated"] is True
    assert result.metadata["row_count"] == 2

    empty = QueryExecutionService(
        Catalog({"fields": [], "rows": []}), timeout_seconds=1, max_rows=2
    )
    result_empty = asyncio.run(empty.execute(_query()))
    assert result_empty.columns == []
    assert result_empty.rows == []


def test_source_errors_and_timeouts_are_structured_and_audited() -> None:
    async def run_failure():
        audit = Audit()
        service = QueryExecutionService(
            Catalog({"ok": False, "error": {"code": "database_unavailable", "message": "offline"}}),
            timeout_seconds=1,
            max_rows=2,
            audit_logger=audit,
        )
        with pytest.raises(QueryExecutionError, match="offline") as error:
            await service.execute(_query())
        return audit, error.value

    audit, error = asyncio.run(run_failure())
    assert error.code == "database_unavailable"
    assert audit.events[0]["outcome"] == "failure"
    assert audit.events[0]["error_code"] == "database_unavailable"

    class SlowCatalog:
        async def query(self, *_args):
            await asyncio.sleep(0.02)
            return {"rows": []}

    async def run_timeout():
        audit_log = Audit()
        service = QueryExecutionService(
            SlowCatalog(), timeout_seconds=0.001, max_rows=2, audit_logger=audit_log
        )
        with pytest.raises(QueryExecutionError) as timeout:
            await service.execute(_query())
        return audit_log, timeout.value

    timeout_audit, timeout_error = asyncio.run(run_timeout())
    assert timeout_error.code == "execution_timeout"
    assert timeout_audit.events[0]["error_code"] == "execution_timeout"


def test_malformed_rows_fail_closed() -> None:
    async def run():
        service = QueryExecutionService(
            Catalog({"columns": ["a", "b"], "rows": [[1]]}),
            timeout_seconds=1,
            max_rows=2,
        )
        with pytest.raises(QueryExecutionError) as error:
            await service.execute(_query())
        return error.value

    assert asyncio.run(run()).code == "invalid_mcp_response"


def test_resolves_catalog_from_validated_server_id() -> None:
    async def run():
        selected = Catalog({"columns": ["value"], "rows": [[11]]})
        resolved: list[str] = []

        def catalog_factory(server_id: str):
            resolved.append(server_id)
            return selected

        service = QueryExecutionService(
            catalog_factory, timeout_seconds=1, max_rows=2
        )
        result = await service.execute(_query())
        return resolved, selected, result

    resolved, selected, result = asyncio.run(run())
    assert resolved == ["runtime-source"]
    assert selected.calls[0][0] == "runtime-catalog"
    assert result.rows == [{"value": 11}]
