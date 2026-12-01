from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol, cast

from app.adapters.mcp_client import MCPAccessError
from app.agents.sql_validation import SQLValidationError, validate_read_only_sql_ast
from app.contracts.query_plan import ValidatedQuery
from app.contracts.query_result import QueryResult
from app.providers.mcp_data import MCPApplicationCatalog


class AuditLogger(Protocol):
    def record(self, event: Mapping[str, Any]) -> None: ...


class QueryExecutionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class QueryExecutionService:
    """Executes validated queries and normalizes arbitrary MCP result shapes."""

    def __init__(
        self,
        catalog: MCPApplicationCatalog | Callable[[str], MCPApplicationCatalog],
        *,
        timeout_seconds: float,
        max_rows: int,
        audit_logger: AuditLogger | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        if timeout_seconds <= 0 or max_rows < 1:
            raise ValueError("Execution timeout and row limit must be positive.")
        self._catalog = catalog
        self._timeout_seconds = timeout_seconds
        self._max_rows = max_rows
        self._audit = audit_logger or _LoggingAuditLogger(
            logger or logging.getLogger(__name__)
        )

    async def execute(
        self,
        query: ValidatedQuery,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> QueryResult:
        started = time.perf_counter()
        limit = min(query.limit, self._max_rows)
        try:
            try:
                validate_read_only_sql_ast(query.statement, query.dialect)
            except SQLValidationError as validation_error:
                raise QueryExecutionError("read_only_violation", str(validation_error)) from validation_error
            async with asyncio.timeout(self._timeout_seconds):
                if callable(self._catalog):
                    try:
                        catalog = self._catalog(query.server_id, principal)  # type: ignore[call-arg]
                    except TypeError:
                        catalog = self._catalog(query.server_id)
                else:
                    catalog = self._catalog
                raw = await catalog.query(
                    query.application_id,
                    query.statement,
                    query.parameters,
                    limit,
                )
            if not isinstance(raw, Mapping):
                raise QueryExecutionError(
                    "invalid_mcp_response", "MCP returned an unsupported query result."
                )
            if raw.get("ok") is False:
                error = raw.get("error")
                code = error.get("code") if isinstance(error, Mapping) else None
                message = error.get("message") if isinstance(error, Mapping) else None
                raise QueryExecutionError(
                    str(code or "query_execution_failed"),
                    str(message or "The data source could not execute the query."),
                )
            elapsed_ms = (time.perf_counter() - started) * 1000
            normalized = normalize_query_result(raw, limit=limit, execution_time_ms=elapsed_ms)
        except TimeoutError as error:
            elapsed_ms = (time.perf_counter() - started) * 1000
            self._audit_event(query, "failure", "execution_timeout", elapsed_ms)
            raise QueryExecutionError(
                "execution_timeout", "The query exceeded its configured execution timeout."
            ) from error
        except MCPAccessError as error:
            elapsed_ms = (time.perf_counter() - started) * 1000
            self._audit_event(query, "failure", error.code, elapsed_ms)
            raise QueryExecutionError(error.code, error.message) from error
        except QueryExecutionError as error:
            elapsed_ms = (time.perf_counter() - started) * 1000
            self._audit_event(query, "failure", error.code, elapsed_ms)
            raise
        except Exception as error:
            elapsed_ms = (time.perf_counter() - started) * 1000
            self._audit_event(query, "failure", "execution_failed", elapsed_ms)
            raise QueryExecutionError(
                "execution_failed", "The validated query could not be completed."
            ) from error

        self._audit_event(query, "success", None, normalized.execution_time_ms)
        return normalized

    def _audit_event(
        self,
        query: ValidatedQuery,
        outcome: str,
        error_code: str | None,
        elapsed_ms: float,
    ) -> None:
        # Keep SQL text, parameter values, and principal data out of audit logs.
        fingerprint = hashlib.sha256(query.statement.encode("utf-8")).hexdigest()[:16]
        self._audit.record(
            {
                "event": "analytics.query_execution",
                "timestamp": datetime.now(UTC).isoformat(),
                "validation_id": query.validation_id,
                "server_id": query.server_id,
                "application_id": query.application_id,
                "query_fingerprint": fingerprint,
                "outcome": outcome,
                "error_code": error_code,
                "limit": min(query.limit, self._max_rows),
                "execution_time_ms": round(elapsed_ms, 3),
            }
        )


class _LoggingAuditLogger:
    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger

    def record(self, event: Mapping[str, Any]) -> None:
        self._logger.info("query audit", extra={"audit": dict(event)})


def normalize_query_result(
    result: Mapping[str, Any], *, limit: int, execution_time_ms: float
) -> QueryResult:
    """Map MCP field/column and mapping/array row variants into one generic shape."""
    raw_columns = result.get("columns", result.get("fields", []))
    if not isinstance(raw_columns, Sequence) or isinstance(raw_columns, (str, bytes)):
        raise QueryExecutionError("invalid_mcp_response", "MCP returned invalid column metadata.")
    columns = list(raw_columns)
    column_names = [_column_name(column) for column in columns]
    if any(name is None for name in column_names):
        raise QueryExecutionError("invalid_mcp_response", "MCP returned an unnamed result column.")

    raw_rows = result.get("rows", [])
    if not isinstance(raw_rows, Sequence) or isinstance(raw_rows, (str, bytes)):
        raise QueryExecutionError("invalid_mcp_response", "MCP returned invalid result rows.")
    if not columns and raw_rows and isinstance(raw_rows[0], Mapping):
        columns = [{"id": key} for key in raw_rows[0]]
        column_names = [_column_name(column) for column in columns]
    normalized_rows: list[dict[str, Any]] = []
    for row in raw_rows[:limit]:
        if isinstance(row, Mapping):
            normalized_rows.append(dict(row))
        elif isinstance(row, Sequence) and not isinstance(row, (str, bytes)):
            if len(row) != len(column_names):
                raise QueryExecutionError(
                    "invalid_mcp_response", "MCP row width does not match its columns."
                )
            normalized_rows.append(
                dict(zip(cast(list[str], column_names), row, strict=True))
            )
        else:
            raise QueryExecutionError(
                "invalid_mcp_response", "MCP returned an unsupported row shape."
            )

    metadata_value = result.get("metadata", {})
    metadata = dict(metadata_value) if isinstance(metadata_value, Mapping) else {}
    returned_count = len(raw_rows)
    source_truncated = bool(result.get("truncated", metadata.get("truncated", False)))
    metadata.update(
        {
            "row_count": len(normalized_rows),
            "row_limit": limit,
            "truncated": source_truncated or returned_count > limit,
        }
    )
    # Preserve opaque server-provided pagination tokens without interpreting them.
    if "next_cursor" in result and "next_cursor" not in metadata:
        metadata["next_cursor"] = result["next_cursor"]
    return QueryResult(
        columns=columns,
        rows=normalized_rows,
        metadata=metadata,
        execution_time_ms=max(execution_time_ms, 0.0),
    )


def _column_name(column: Any) -> str | None:
    if isinstance(column, str):
        return column
    if isinstance(column, Mapping):
        name = column.get("id", column.get("name"))
        return name if isinstance(name, str) else None
    return None
