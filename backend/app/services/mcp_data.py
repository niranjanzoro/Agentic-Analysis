from collections.abc import Mapping
from typing import Any

from app.adapters.mcp_client import MCPDataCatalog, build_catalog
from app.agents.sql_validation import SQLValidationError, validate_read_only_sql_ast
from app.config import Settings


class MCPDataService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _catalog(
        self, server_id: str, principal: Mapping[str, Any] | None = None
    ) -> MCPDataCatalog:
        token = self._settings.mcp_service_tokens.get(server_id, self._settings.mcp_service_token)
        signing_key = (
            self._settings.mcp_context_signing_private_key
            or self._settings.mcp_context_signing_key
        )
        algorithm = (
            self._settings.mcp_context_algorithm
            if self._settings.mcp_context_signing_private_key
            else ("HS256" if self._settings.mcp_context_signing_key else self._settings.mcp_context_algorithm)
        )
        return build_catalog(
            server_id,
            self._settings.mcp_server_urls,
            self._settings.mcp_timeout_seconds,
            service_token=token,
            context_signing_key=signing_key,
            context_algorithm=algorithm,
            context_key_id=self._settings.mcp_context_signing_key_id,
            context_issuer=self._settings.mcp_context_issuer,
            context_ttl_seconds=self._settings.mcp_context_ttl_seconds,
            principal=principal,
            require_auth=self._settings.mcp_require_auth,
        )

    async def applications(
        self, server_id: str, *, principal: Mapping[str, Any] | None = None
    ) -> Mapping[str, Any]:
        return await self._catalog(server_id, principal=principal).applications()

    async def capabilities(
        self,
        server_id: str,
        application_id: str,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        return await self._catalog(server_id, principal=principal).capabilities(application_id)

    async def schema(
        self,
        server_id: str,
        application_id: str,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        return await self._catalog(server_id, principal=principal).schema(application_id)

    async def table(
        self,
        server_id: str,
        application_id: str,
        table_id: str,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        return await self._catalog(server_id, principal=principal).table(application_id, table_id)

    async def columns(
        self,
        server_id: str,
        application_id: str,
        table_id: str,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        return await self._catalog(server_id, principal=principal).columns(application_id, table_id)

    async def relationships(
        self,
        server_id: str,
        application_id: str,
        table_id: str | None,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        return await self._catalog(server_id, principal=principal).relationships(
            application_id, table_id
        )

    async def query(
        self,
        server_id: str,
        application_id: str,
        statement: str,
        parameters: Mapping[str, Any],
        limit: int | None,
        *,
        principal: Mapping[str, Any] | None = None,
        dialect: str = "mysql",
    ) -> Mapping[str, Any]:
        try:
            validate_read_only_sql_ast(statement, dialect)
        except SQLValidationError as error:
            from app.adapters.mcp_client import MCPAccessError

            raise MCPAccessError("read_only_violation", str(error)) from error
        bounded = min(limit or self._settings.query_max_rows, self._settings.query_max_rows)
        return await self._catalog(server_id, principal=principal).query(
            application_id, statement, parameters, bounded
        )


def get_mcp_data_service(settings: Settings) -> MCPDataService:
    return MCPDataService(settings)
