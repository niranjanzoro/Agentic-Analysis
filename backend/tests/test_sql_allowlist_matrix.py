from __future__ import annotations

import pytest

from app.agents.sql_validation import SQLValidationError, validate_read_only_sql_ast


@pytest.mark.parametrize("dialect", ["mysql", "postgres", "sqlite"])
@pytest.mark.parametrize(
    "bad_sql",
    [
        "INSERT INTO orders (id) VALUES (1)",
        "UPDATE orders SET amount = 0",
        "DELETE FROM orders",
        "DROP TABLE orders",
        "ALTER TABLE orders ADD COLUMN x INT",
        "TRUNCATE TABLE orders",
        "CREATE TABLE evil (id INT)",
        "REPLACE INTO orders (id) VALUES (1)",
        "GRANT SELECT ON orders TO public",
        "REVOKE SELECT ON orders FROM public",
        "CALL dangerous_proc()",
        "EXECUTE immediate_stmt",
        "SELECT 1; DROP TABLE orders",
        "SELECT * FROM orders FOR UPDATE",
        "SELECT * FROM orders FOR SHARE",
        "SELECT SLEEP(10) FROM orders",
        "SELECT LOAD_FILE('/etc/passwd') FROM orders",
        "SELECT BENCHMARK(1000000, MD5('a')) FROM orders",
        "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x",
        "SELECT /* comment */ * FROM orders INTO OUTFILE '/tmp/x'",
    ],
)
def test_rejected_queries_across_dialects(dialect: str, bad_sql: str) -> None:
    with pytest.raises(SQLValidationError):
        validate_read_only_sql_ast(bad_sql, dialect)


@pytest.mark.parametrize("dialect", ["mysql", "postgres", "sqlite"])
@pytest.mark.parametrize(
    "good_sql",
    [
        "SELECT region, SUM(amount) AS total FROM orders GROUP BY region LIMIT 10",
        "SELECT COUNT(*) AS cnt FROM orders LIMIT 5",
        "SELECT o.id, c.name FROM orders o JOIN customers c ON o.customer_id = c.id LIMIT 20",
        "WITH top_orders AS (SELECT region, amount FROM orders) SELECT region, AVG(amount) FROM top_orders GROUP BY region LIMIT 10",
        "SELECT CASE WHEN amount > 100 THEN 'high' ELSE 'low' END AS tier, COUNT(*) FROM orders GROUP BY tier LIMIT 10",
        "SELECT region, ROW_NUMBER() OVER (ORDER BY amount DESC) AS rn FROM orders LIMIT 10",
    ],
)
def test_accepted_analytical_queries_across_dialects(dialect: str, good_sql: str) -> None:
    expr, _entities, _fields = validate_read_only_sql_ast(good_sql, dialect)
    assert expr is not None
