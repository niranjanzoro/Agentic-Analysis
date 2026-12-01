from __future__ import annotations

from typing import Any

from data_access import ConnectorSettings, ReflectedMySQLAccess


def _mock_access(row_count_returned: int, max_rows: int = 5) -> ReflectedMySQLAccess:
    access = ReflectedMySQLAccess(ConnectorSettings(demo_databases="sales_db", demo_max_rows=max_rows))

    class FakeResult:
        def mappings(self):
            return self

        def __iter__(self):
            return iter({"id": idx} for idx in range(row_count_returned))

        def keys(self):
            return ["id"]

    class FakeExplainResult:
        def all(self):
            return []

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *_args: Any):
            return None

        def execute(self, stmt: Any, _params: Any = None):
            s = str(stmt)
            if s.startswith("SET SESSION"):
                return FakeExplainResult()
            if s.startswith("EXPLAIN"):
                return FakeExplainResult()
            return FakeResult()

    class FakeEngine:
        def connect(self):
            return FakeConn()

    access._engine = lambda _app: FakeEngine()  # type: ignore[method-assign]
    access._tables = lambda _app: ["orders"]  # type: ignore[method-assign]
    return access


def test_exact_limit_rows_not_flagged_truncated() -> None:
    access = _mock_access(row_count_returned=5, max_rows=5)
    res = access.execute_query("sales_db", "SELECT id FROM orders", {}, 5)
    assert res["row_count"] == 5
    assert res["truncated"] is False


def test_limit_plus_one_rows_flagged_truncated() -> None:
    access = _mock_access(row_count_returned=6, max_rows=5)
    res = access.execute_query("sales_db", "SELECT id FROM orders", {}, 5)
    assert res["row_count"] == 5
    assert res["truncated"] is True
