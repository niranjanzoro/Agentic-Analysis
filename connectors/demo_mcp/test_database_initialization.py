import os

import pytest
from sqlalchemy import MetaData, Table, create_engine, func, inspect, select
from sqlalchemy.engine import URL

from data_access import ConnectorSettings, ReflectedMySQLAccess


def _database_names() -> list[str]:
    return [value.strip() for value in os.getenv("DEMO_DATABASES", "").split(",") if value.strip()]


@pytest.mark.parametrize("database", _database_names())
def test_configured_demo_source_has_seeded_discoverable_relations(database: str) -> None:
    url = URL.create(
        "mysql+pymysql",
        username=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        host=os.getenv("MYSQL_HOST", "localhost"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        database=database,
    )
    engine = create_engine(url, pool_pre_ping=True)
    try:
        inspector = inspect(engine)
        objects = inspector.get_table_names()
        assert objects, f"No objects discovered in configured source {database}"
        assert any(inspector.get_columns(name) for name in objects)
        assert any(inspector.get_foreign_keys(name) for name in objects)
        metadata = MetaData()
        with engine.connect() as connection:
            total = sum(
                connection.execute(select(func.count()).select_from(Table(name, metadata, autoload_with=engine))).scalar_one()
                for name in objects
            )
        assert total > 0, f"No seed records found in configured source {database}"
        access = ReflectedMySQLAccess(
            ConnectorSettings(
                mysql_host=os.getenv("MYSQL_HOST", "localhost"),
                mysql_port=int(os.getenv("MYSQL_PORT", "3306")),
                mysql_user=os.environ["MYSQL_USER"],
                mysql_password=os.environ["MYSQL_PASSWORD"],
                demo_databases=database,
            )
        )
        query_result = access.execute_query(database, "SELECT 1 AS validation_probe", {}, 3)
        assert query_result["ok"] is True
        assert query_result["row_count"] == 1
        access.close()
    finally:
        engine.dispose()
