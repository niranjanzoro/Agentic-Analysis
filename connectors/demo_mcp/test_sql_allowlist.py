from __future__ import annotations

import pytest

from data_access import ConnectorSettings, DataAccessError, ReflectedMySQLAccess


def _access() -> ReflectedMySQLAccess:
    access = ReflectedMySQLAccess(ConnectorSettings(demo_databases="sales_db", demo_max_rows=50))
    access._engine = lambda _app: object()  # type: ignore[method-assign]
    access._tables = lambda _app: ["orders", "customers"]  # type: ignore[method-assign]
    return access


@pytest.mark.parametrize(
    "bad_sql",
    [
        "SELECT CUSTOM_EVIL_FN(1) FROM orders",
        "SELECT BENCHMARK(100000, 1+1) FROM orders",
        "SELECT GET_LOCK('a', 1) FROM orders",
        "SELECT * FROM orders LOCK IN SHARE MODE",
        "SELECT * FROM orders INTO DUMPFILE '/tmp/out'",
        "WITH bad AS (DELETE FROM orders) SELECT * FROM orders",
        "SELECT * FROM orders; SELECT * FROM customers",
    ],
)
def test_connector_rejects_disallowed_functions_and_constructs(bad_sql: str) -> None:
    access = _access()
    with pytest.raises(DataAccessError):
        access.validate_query("sales_db", bad_sql, 10)


def test_connector_accepts_cte_and_window_analytics() -> None:
    access = _access()
    _eng, compiled, limit = access.validate_query(
        "sales_db",
        "WITH agg AS (SELECT customer_id, SUM(amount) AS total FROM orders GROUP BY customer_id) "
        "SELECT a.customer_id, c.name, a.total FROM agg a JOIN customers c ON a.customer_id = c.id",
        10,
    )
    assert limit == 10
    assert "orders" in compiled
