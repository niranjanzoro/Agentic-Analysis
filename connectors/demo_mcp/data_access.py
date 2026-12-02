from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from importlib import import_module
from typing import Any, Protocol

import sqlglot
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import MetaData, Table, create_engine, inspect, select, text
from sqlalchemy.engine import URL, Engine


_ALLOWED_ANALYTICAL_FUNCTIONS: frozenset[str] = frozenset(
    {
        "ABS",
        "AVG",
        "CASE",
        "CAST",
        "CEIL",
        "CEILING",
        "COALESCE",
        "CONCAT",
        "COUNT",
        "DATE",
        "DATE_FORMAT",
        "DATE_TRUNC",
        "DAY",
        "DENSE_RANK",
        "EXTRACT",
        "FLOOR",
        "IF",
        "IFNULL",
        "LAG",
        "LEAD",
        "LENGTH",
        "LOWER",
        "MAX",
        "MIN",
        "MONTH",
        "NULLIF",
        "QUARTER",
        "RANK",
        "ROUND",
        "ROW_NUMBER",
        "STRFTIME",
        "STR_TO_DATE",
        "SUBSTRING",
        "SUM",
        "TIME_TO_STR",
        "TRIM",
        "TRY_CAST",
        "TS_OR_DS_TO_TIMESTAMP",
        "UPPER",
        "WEEK",
        "YEAR",
    }
)


class ConnectorSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env", "../../.env"), extra="ignore"
    )

    mysql_host: str = "localhost"
    mysql_port: int = 3306
    mysql_user: str = ""
    mysql_password: str = ""
    query_dialect: str = Field(default="mysql", min_length=1)
    source_access_provider: str = "data_access:ReflectedMySQLAccess"
    demo_databases: str = ""
    demo_max_rows: int = Field(default=100, ge=1)
    demo_max_result_bytes: int = Field(default=1_000_000, ge=1)
    query_timeout_seconds: int = Field(default=10, ge=1)
    query_denied_functions: str = "SLEEP,BENCHMARK,GET_LOCK,RELEASE_LOCK,LOAD_FILE"
    mcp_host: str = "0.0.0.0"
    mcp_port: int = 8090
    mcp_allowed_hosts: str = "localhost:8090,127.0.0.1:8090"
    app_env: str = "development"
    mcp_require_auth: bool = True
    mcp_service_token: str = ""
    mcp_require_user_context: bool = True
    mcp_context_signing_key: str = ""
    mcp_context_public_keys_json: str = "{}"
    mcp_context_allowed_algorithms: str = "RS256,ES256,HS256"
    mcp_context_clock_skew_seconds: int = Field(default=10, ge=0, le=60)
    mcp_context_issuer: str = "analytics-backend"
    mcp_context_audience: str = ""
    mcp_server_id: str = ""
    mcp_tool_permissions_json: str = "{}"

    @property
    def database_names(self) -> tuple[str, ...]:
        return tuple(value.strip() for value in self.demo_databases.split(",") if value.strip())


class DataAccessError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def as_payload(self) -> dict[str, Any]:
        return {"ok": False, "error": {"code": self.code, "message": self.message}}


class SourceAccess(Protocol):
    def list_applications(self) -> dict[str, Any]: ...
    def list_capabilities(self, application_id: str) -> dict[str, Any]: ...
    def discover_schema(self, application_id: str) -> dict[str, Any]: ...
    def get_table_metadata(self, application_id: str, table_id: str) -> dict[str, Any]: ...
    def get_column_metadata(self, application_id: str, table_id: str) -> dict[str, Any]: ...
    def get_relationship_metadata(self, application_id: str, table_id: str | None = None) -> dict[str, Any]: ...
    def execute_query(self, application_id: str, query: str, parameters: dict[str, Any] | None, limit: int | None) -> dict[str, Any]: ...


def _json_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


class ReflectedMySQLAccess:
    """Generic read-only data access over configured MySQL schemas."""

    def __init__(self, settings: ConnectorSettings) -> None:
        self._settings = settings
        self._engines: dict[str, Engine] = {}
        self._capabilities = (
            {"id": "applications.discover", "tool": "list_applications", "read_only": True},
            {"id": "capabilities.discover", "tool": "list_capabilities", "read_only": True},
            {"id": "schema.discover", "tool": "discover_schema", "read_only": True},
            {"id": "table.metadata", "tool": "get_table_metadata", "read_only": True},
            {"id": "column.metadata", "tool": "get_column_metadata", "read_only": True},
            {"id": "relationship.metadata", "tool": "get_relationship_metadata", "read_only": True},
            {"id": "query.read", "tool": "execute_query", "read_only": True},
        )

    def _engine(self, application_id: str) -> Engine:
        if application_id not in self._settings.database_names:
            raise DataAccessError("unknown_application", "The requested application is not registered.")
        if application_id not in self._engines:
            url = URL.create(
                "mysql+pymysql",
                username=self._settings.mysql_user,
                password=self._settings.mysql_password,
                host=self._settings.mysql_host,
                port=self._settings.mysql_port,
                database=application_id,
                query={
                    "connect_timeout": str(self._settings.query_timeout_seconds),
                    "read_timeout": str(self._settings.query_timeout_seconds),
                    "write_timeout": str(self._settings.query_timeout_seconds),
                },
            )
            self._engines[application_id] = create_engine(url, pool_pre_ping=True)
        return self._engines[application_id]

    def close(self) -> None:
        for engine in self._engines.values():
            engine.dispose()
        self._engines.clear()

    def _tables(self, application_id: str) -> list[str]:
        return inspect(self._engine(application_id)).get_table_names()

    def _table(self, application_id: str, table_id: str) -> tuple[Engine, Table]:
        engine = self._engine(application_id)
        if table_id not in self._tables(application_id):
            raise DataAccessError("unknown_object", "The requested object is not present in discovered metadata.")
        return engine, Table(table_id, MetaData(), autoload_with=engine)

    def list_applications(self) -> dict[str, Any]:
        return {
            "ok": True,
            "applications": [
                {
                    "id": name,
                    "kind": "database",
                    "metadata_available": True,
                    "query_dialect": self._settings.query_dialect,
                }
                for name in self._settings.database_names
            ],
        }

    def list_capabilities(self, application_id: str) -> dict[str, Any]:
        self._engine(application_id)
        return {"ok": True, "application_id": application_id, "capabilities": list(self._capabilities)}

    def discover_schema(self, application_id: str) -> dict[str, Any]:
        engine = self._engine(application_id)
        inspector = inspect(engine)
        return {
            "ok": True,
            "application_id": application_id,
            "objects": [self.get_table_metadata(application_id, name)["table"] for name in inspector.get_table_names()],
        }

    def get_table_metadata(self, application_id: str, table_id: str) -> dict[str, Any]:
        engine, _ = self._table(application_id, table_id)
        inspector = inspect(engine)
        return {
            "ok": True,
            "application_id": application_id,
            "table": {
                "id": table_id,
                "kind": "table",
                "columns": self.get_column_metadata(application_id, table_id)["columns"],
                "primary_key": inspector.get_pk_constraint(table_id),
                "relationships": inspector.get_foreign_keys(table_id),
            },
        }

    def get_column_metadata(self, application_id: str, table_id: str) -> dict[str, Any]:
        engine, _ = self._table(application_id, table_id)
        inspector = inspect(engine)
        return {
            "ok": True,
            "application_id": application_id,
            "table_id": table_id,
            "columns": [
                {
                    "id": item["name"],
                    "type": str(item["type"]),
                    "nullable": item["nullable"],
                    "default": item.get("default"),
                    "primary_key": item.get("primary_key", False),
                }
                for item in inspector.get_columns(table_id)
            ],
        }

    def get_relationship_metadata(self, application_id: str, table_id: str | None = None) -> dict[str, Any]:
        engine = self._engine(application_id)
        inspector = inspect(engine)
        table_names = self._tables(application_id)
        if table_id is not None and table_id not in table_names:
            raise DataAccessError("unknown_object", "The requested object is not present in discovered metadata.")
        names = [table_id] if table_id else table_names
        relationships = [
            {"table_id": name, **foreign_key}
            for name in names
            for foreign_key in inspector.get_foreign_keys(name)
        ]
        return {"ok": True, "application_id": application_id, "relationships": relationships}

    def validate_query(self, application_id: str, query: str, limit: int | None) -> tuple[Engine, str, int]:
        if re.search(r";\s*\S", query.rstrip().rstrip(";")):
            raise DataAccessError("invalid_query", "Multiple statements are not supported.")
        dialect = self._settings.query_dialect or "mysql"
        try:
            statements = sqlglot.parse(query, read=dialect)
        except sqlglot.errors.ParseError as error:
            raise DataAccessError("invalid_query", "Query syntax is invalid.") from error
        if len(statements) != 1 or statements[0] is None:
            raise DataAccessError("invalid_query", "Exactly one query statement is required.")
        expression = statements[0]
        from sqlglot import exp

        if not isinstance(expression, exp.Select) or expression.find(exp.Into) or expression.find(exp.Lock):
            raise DataAccessError("read_only_violation", "Only read-only SELECT queries are supported.")
        for forbidden_type in (
            exp.Insert,
            exp.Update,
            exp.Delete,
            exp.Drop,
            exp.Alter,
            exp.Create,
            exp.Merge,
            exp.Command,
        ):
            if expression.find(forbidden_type):
                raise DataAccessError("read_only_violation", "Only read-only SELECT queries are supported.")
        compiled = expression.sql(dialect=dialect)
        if re.search(
            r"\b(FOR\s+(UPDATE|SHARE)|LOCK\s+IN\s+SHARE\s+MODE|INTO\s+(OUTFILE|DUMPFILE))\b",
            compiled,
            re.IGNORECASE,
        ):
            raise DataAccessError("read_only_violation", "Locking or file-export reads are not supported.")
        engine = self._engine(application_id)
        valid_tables = set(self._tables(application_id))
        cte_names = {cte.alias_or_name for cte in expression.find_all(exp.CTE) if cte.alias_or_name}
        for table in expression.find_all(exp.Table):
            if table.db and table.db != application_id:
                raise DataAccessError("source_scope_violation", "Queries may only reference the selected source.")
            if table.name in cte_names:
                continue
            if table.name not in valid_tables:
                raise DataAccessError("unknown_object", "Query references an object absent from discovered metadata.")
        denied_functions = {name.strip().upper() for name in self._settings.query_denied_functions.split(",") if name.strip()}
        for function in expression.find_all(exp.Func):
            if isinstance(function, exp.Anonymous):
                raise DataAccessError("query_function_denied", "Query uses a function disallowed by execution policy.")
            function_name = function.sql_name().upper()
            if function_name in denied_functions or function_name not in _ALLOWED_ANALYTICAL_FUNCTIONS:
                raise DataAccessError("query_function_denied", "Query uses a function disallowed by execution policy.")
        bounded = max(1, min(limit if limit is not None else self._settings.demo_max_rows, self._settings.demo_max_rows))
        expression = expression.limit(bounded + 1, copy=False)
        compiled = expression.sql(dialect=dialect)
        return engine, compiled, bounded

    def execute_query(self, application_id: str, query: str, parameters: dict[str, Any] | None = None, limit: int | None = None) -> dict[str, Any]:
        engine, validated_query, bounded_limit = self.validate_query(application_id, query, limit)
        try:
            with engine.connect() as connection:
                connection.execute(text(f"SET SESSION max_execution_time = {self._settings.query_timeout_seconds * 1000}"))
                connection.execute(text(f"EXPLAIN {validated_query}"), parameters or {}).all()
                result = connection.execute(text(validated_query), parameters or {})
                rows = []
                total_bytes = 0
                for row in result.mappings():
                    record = {key: _json_value(value) for key, value in row.items()}
                    total_bytes += len(json.dumps(record, ensure_ascii=False, default=str).encode("utf-8"))
                    if total_bytes > self._settings.demo_max_result_bytes:
                        raise DataAccessError("result_size_limit", "Query result exceeded the configured response-size limit.")
                    rows.append(record)
        except DataAccessError:
            raise
        except Exception as error:
            raise DataAccessError("query_execution_failed", "The validated query could not be executed.") from error
        return {
            "ok": True,
            "application_id": application_id,
            "fields": [{"id": column} for column in result.keys()],
            "rows": rows[:bounded_limit],
            "row_count": min(len(rows), bounded_limit),
            "truncated": len(rows) > bounded_limit,
        }


def load_source_access(settings: ConnectorSettings) -> SourceAccess:
    """Create the configured source adapter; database-specific code stays at this edge."""
    module_name, separator, class_name = settings.source_access_provider.partition(":")
    if not separator or not module_name or not class_name:
        raise ValueError("Source access provider must use module:Class form.")
    try:
        provider_class = getattr(import_module(module_name), class_name)
        provider = provider_class(settings)
    except (ImportError, AttributeError, TypeError) as error:
        raise ValueError("The configured source access provider could not be loaded.") from error
    required_methods = (
        "list_applications",
        "list_capabilities",
        "discover_schema",
        "get_table_metadata",
        "get_column_metadata",
        "get_relationship_metadata",
        "execute_query",
    )
    if not all(callable(getattr(provider, method, None)) for method in required_methods):
        raise TypeError("Source access provider does not implement the source access contract.")
    return provider
