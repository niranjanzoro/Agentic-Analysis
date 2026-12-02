from collections.abc import Mapping
from typing import Any

from app.adapters.mcp_client import MCPDataCatalog, build_catalog
from app.agents.sql_validation import SQLValidationError, validate_read_only_sql_ast
from app.config import Settings
from app.contracts.security import Policy
from app.security import PolicyAuthorizationService


class MCPDataService:
    def __init__(
        self,
        settings: Settings,
        authorization: PolicyAuthorizationService | None = None,
    ) -> None:
        self._settings = settings
        self._authorization = authorization or PolicyAuthorizationService(
            [Policy.model_validate(item) for item in settings.authorization_policies]
        )

    async def _effective_principal(
        self, server_id: str, principal: Mapping[str, Any] | None
    ) -> Mapping[str, Any] | None:
        if principal is None:
            return None
        granted = await self._authorization.granted_mcp_actions(principal, server_id=server_id)
        if not granted:
            return principal
        merged = dict(principal)
        existing = [
            p.get("permission_id") if isinstance(p, Mapping) else str(p)
            for p in (merged.get("permissions") or [])
        ]
        all_perms = sorted({*existing, *granted} - {""})
        merged["permissions"] = [{"permission_id": p} for p in all_perms]
        return merged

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
        eff = await self._effective_principal(server_id, principal)
        return await self._catalog(server_id, principal=eff).applications()

    async def capabilities(
        self,
        server_id: str,
        application_id: str,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        eff = await self._effective_principal(server_id, principal)
        return await self._catalog(server_id, principal=eff).capabilities(application_id)

    async def schema(
        self,
        server_id: str,
        application_id: str,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        eff = await self._effective_principal(server_id, principal)
        return await self._catalog(server_id, principal=eff).schema(application_id)

    async def table(
        self,
        server_id: str,
        application_id: str,
        table_id: str,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        eff = await self._effective_principal(server_id, principal)
        return await self._catalog(server_id, principal=eff).table(application_id, table_id)

    async def columns(
        self,
        server_id: str,
        application_id: str,
        table_id: str,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        eff = await self._effective_principal(server_id, principal)
        return await self._catalog(server_id, principal=eff).columns(application_id, table_id)

    async def relationships(
        self,
        server_id: str,
        application_id: str,
        table_id: str | None,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        eff = await self._effective_principal(server_id, principal)
        return await self._catalog(server_id, principal=eff).relationships(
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
        eff = await self._effective_principal(server_id, principal)
        return await self._catalog(server_id, principal=eff).query(
            application_id, statement, parameters, bounded
        )


def get_mcp_data_service(settings: Settings) -> MCPDataService:
    return MCPDataService(settings)
