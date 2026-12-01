from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import httpx
import jwt
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent

from app.providers.mcp_data import MCPDataClient


class MCPAccessError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


_ALLOWED_CONTEXT_ALGORITHMS: frozenset[str] = frozenset({"RS256", "ES256", "HS256"})


def mint_user_context_token(
    principal: Mapping[str, Any],
    *,
    signing_key: str,
    issuer: str,
    audience: str,
    ttl_seconds: int = 60,
    algorithm: str = "HS256",
    key_id: str | None = None,
) -> str:
    """Mint a short-lived, audience-bound JWT carrying verified user and tenant claims."""
    if algorithm not in _ALLOWED_CONTEXT_ALGORITHMS:
        raise MCPAccessError("invalid_signing_algorithm", "Unsupported MCP context signing algorithm.")
    if not signing_key or not signing_key.strip():
        raise MCPAccessError("missing_signing_key", "MCP user context signing key is not configured.")
    user_id = str(principal.get("user_id") or "").strip()
    if not user_id:
        raise MCPAccessError("missing_user_context", "Cannot propagate an empty user identity.")
    attributes = principal.get("attributes")
    tenant_id = principal.get("tenant_id")
    if not tenant_id and isinstance(attributes, Mapping):
        tenant_id = attributes.get("tenant_id")
    tenant_str = str(tenant_id or "default").strip() or "default"
    raw_roles = principal.get("roles", [])
    roles = [
        str(r.get("role_id")) if isinstance(r, Mapping) else str(getattr(r, "role_id", r))
        for r in raw_roles
    ] if isinstance(raw_roles, Sequence) and not isinstance(raw_roles, (str, bytes)) else []
    raw_perms = principal.get("permissions", [])
    permissions: set[str] = set()
    if isinstance(raw_perms, Sequence) and not isinstance(raw_perms, (str, bytes)):
        for p in raw_perms:
            val = p.get("permission_id") if isinstance(p, Mapping) else getattr(p, "permission_id", p)
            if val:
                permissions.add(str(val))
    if isinstance(raw_roles, Sequence) and not isinstance(raw_roles, (str, bytes)):
        for r in raw_roles:
            role_perms = r.get("permissions", []) if isinstance(r, Mapping) else getattr(r, "permissions", [])
            for p in role_perms:
                val = p.get("permission_id") if isinstance(p, Mapping) else getattr(p, "permission_id", p)
                if val:
                    permissions.add(str(val))
    now = int(time.time())
    payload = {
        "sub": user_id,
        "tenant_id": tenant_str,
        "roles": roles,
        "permissions": sorted(permissions),
        "iss": issuer,
        "aud": audience,
        "iat": now,
        "nbf": now,
        "exp": now + ttl_seconds,
        "jti": uuid4().hex,
    }
    headers = {"kid": key_id} if key_id else None
    return jwt.encode(payload, signing_key, algorithm=algorithm, headers=headers)


class StreamableHTTPMCPClient:
    """Generic MCP client; schema/application identifiers only pass through to the server."""

    def __init__(
        self,
        endpoint: str,
        timeout_seconds: int = 15,
        *,
        service_token: str = "",
        context_signing_key: str = "",
        context_algorithm: str = "HS256",
        context_key_id: str | None = None,
        context_issuer: str = "analytics-backend",
        context_audience: str = "",
        context_ttl_seconds: int = 60,
        principal: Mapping[str, Any] | None = None,
        require_auth: bool = True,
    ) -> None:
        self._endpoint = endpoint
        self._timeout_seconds = timeout_seconds
        self._service_token = service_token
        self._context_signing_key = context_signing_key
        self._context_algorithm = context_algorithm
        self._context_key_id = context_key_id
        self._context_issuer = context_issuer
        self._context_audience = context_audience
        self._context_ttl_seconds = context_ttl_seconds
        self._principal = dict(principal) if principal is not None else None
        self._require_auth = require_auth

    def _headers(self) -> dict[str, str]:
        if self._require_auth:
            if not self._service_token or not self._service_token.strip():
                raise MCPAccessError(
                    "missing_service_credential",
                    "MCP service credential is required.",
                )
            if self._principal is None:
                raise MCPAccessError(
                    "missing_user_context",
                    "An authenticated user principal is required for MCP calls.",
                )
            if not self._context_signing_key or not self._context_signing_key.strip():
                raise MCPAccessError(
                    "missing_signing_key",
                    "MCP user context signing key is not configured.",
                )
        headers: dict[str, str] = {}
        if self._service_token:
            headers["Authorization"] = f"Bearer {self._service_token}"
        if self._principal is not None and self._context_signing_key:
            headers["X-MCP-User-Context"] = mint_user_context_token(
                self._principal,
                signing_key=self._context_signing_key,
                issuer=self._context_issuer,
                audience=self._context_audience or self._endpoint,
                ttl_seconds=self._context_ttl_seconds,
                algorithm=self._context_algorithm,
                key_id=self._context_key_id,
            )
        return headers

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[ClientSession]:
        async with asyncio.timeout(self._timeout_seconds):
            headers = self._headers()
            async with httpx.AsyncClient(headers=headers, timeout=self._timeout_seconds) as http_client:
                async with streamable_http_client(self._endpoint, http_client=http_client) as (
                    reader,
                    writer,
                    _session_id,
                ):
                    async with ClientSession(reader, writer) as session:
                        await session.initialize()
                        yield session

    async def discover_tools(self) -> Sequence[Mapping[str, Any]]:
        try:
            async with self._session() as session:
                result = await session.list_tools()
                return [
                    {
                        "id": tool.name,
                        "description": tool.description or "",
                        "input_schema": getattr(tool, "inputSchema", {}),
                    }
                    for tool in result.tools
                ]
        except TimeoutError as error:
            raise MCPAccessError("mcp_timeout", "MCP capability discovery exceeded its configured timeout.") from error
        except MCPAccessError:
            raise
        except Exception as error:
            raise MCPAccessError("mcp_unavailable", "The configured MCP server could not be reached.") from error

    async def invoke(self, capability_id: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        try:
            async with self._session() as session:
                result = await session.call_tool(capability_id, dict(arguments))
                structured = getattr(result, "structuredContent", None) or getattr(result, "structured_content", None)
                if structured is None:
                    texts = [item.text for item in result.content if isinstance(item, TextContent)]
                    if texts:
                        try:
                            structured = json.loads(texts[0])
                        except json.JSONDecodeError:
                            structured = {"content": texts}
                    else:
                        structured = {}
                if result.isError:
                    error = structured.get("error", {}) if isinstance(structured, dict) else {}
                    raise MCPAccessError(str(error.get("code", "mcp_tool_error")), str(error.get("message", "MCP capability failed.")))
                if isinstance(structured, Mapping) and structured.get("ok") is False:
                    error = structured.get("error", {})
                    raise MCPAccessError(str(error.get("code", "mcp_tool_error")), str(error.get("message", "MCP capability failed.")))
                if not isinstance(structured, Mapping):
                    raise MCPAccessError("invalid_mcp_response", "MCP capability returned an unexpected response shape.")
                return structured
        except TimeoutError as error:
            raise MCPAccessError("mcp_timeout", "MCP capability invocation exceeded its configured timeout.") from error
        except MCPAccessError:
            raise
        except Exception as error:
            raise MCPAccessError("mcp_unavailable", "The configured MCP capability could not be reached.") from error


class MCPDataCatalog:
    """Implements the source-neutral metadata operations over advertised MCP capabilities."""

    def __init__(
        self,
        client: MCPDataClient,
        *,
        cache_key: tuple[str, str, str, str] | None = None,
        cache_ttl_seconds: float = 60.0,
    ) -> None:
        self._client = client
        self._cache_key = cache_key
        self._cache_ttl_seconds = cache_ttl_seconds
        self._discovered_tools: set[str] | None = None
        self._discovered_at: float = 0.0

    def invalidate_cache(self) -> None:
        self._discovered_tools = None
        self._discovered_at = 0.0

    async def _advertised_tools(self) -> set[str]:
        now = time.monotonic()
        if (
            self._discovered_tools is not None
            and (now - self._discovered_at) < self._cache_ttl_seconds
        ):
            return self._discovered_tools
        tools = {str(item["id"]) for item in await self._client.discover_tools()}
        self._discovered_tools = tools
        self._discovered_at = now
        return tools

    async def _invoke(self, capability_id: str, arguments: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
        advertised = await self._advertised_tools()
        if capability_id not in advertised:
            self.invalidate_cache()
            advertised = await self._advertised_tools()
            if capability_id not in advertised:
                raise MCPAccessError(
                    "unsupported_capability",
                    "This MCP server does not advertise the requested data capability.",
                )
        try:
            return await self._client.invoke(capability_id, arguments or {})
        except MCPAccessError as error:
            if error.code in {"unknown_capability", "mcp_unavailable"}:
                self.invalidate_cache()
            raise

    async def applications(self) -> Mapping[str, Any]:
        return await self._invoke("list_applications")

    async def capabilities(self, application_id: str) -> Mapping[str, Any]:
        return await self._invoke("list_capabilities", {"application_id": application_id})

    async def schema(self, application_id: str) -> Mapping[str, Any]:
        return await self._invoke("discover_schema", {"application_id": application_id})

    async def table(self, application_id: str, table_id: str) -> Mapping[str, Any]:
        return await self._invoke("get_table_metadata", {"application_id": application_id, "table_id": table_id})

    async def columns(self, application_id: str, table_id: str) -> Mapping[str, Any]:
        return await self._invoke("get_column_metadata", {"application_id": application_id, "table_id": table_id})

    async def relationships(self, application_id: str, table_id: str | None = None) -> Mapping[str, Any]:
        arguments: dict[str, Any] = {"application_id": application_id}
        if table_id is not None:
            arguments["table_id"] = table_id
        return await self._invoke("get_relationship_metadata", arguments)

    async def query(
        self,
        application_id: str,
        statement: str,
        parameters: Mapping[str, Any] | None,
        limit: int,
    ) -> Mapping[str, Any]:
        return await self._invoke(
            "execute_query",
            {"application_id": application_id, "query": statement, "parameters": dict(parameters or {}), "limit": limit},
        )


def build_catalog(
    server_id: str,
    server_urls: Mapping[str, str],
    timeout_seconds: int = 15,
    *,
    service_token: str = "",
    context_signing_key: str = "",
    context_algorithm: str = "HS256",
    context_key_id: str | None = None,
    context_issuer: str = "analytics-backend",
    context_ttl_seconds: int = 60,
    principal: Mapping[str, Any] | None = None,
    require_auth: bool = True,
) -> MCPDataCatalog:
    endpoint = server_urls.get(server_id)
    if endpoint is None:
        raise MCPAccessError("unknown_server", "The requested MCP server is not configured.")
    user_id = str(principal.get("user_id") or "anonymous") if principal else "anonymous"
    tenant_id = str(principal.get("tenant_id") or "default") if principal else "anonymous"
    return MCPDataCatalog(
        StreamableHTTPMCPClient(
            endpoint,
            timeout_seconds,
            service_token=service_token,
            context_signing_key=context_signing_key,
            context_algorithm=context_algorithm,
            context_key_id=context_key_id,
            context_issuer=context_issuer,
            context_audience=server_id,
            context_ttl_seconds=context_ttl_seconds,
            principal=principal,
            require_auth=require_auth,
        ),
        cache_key=(server_id, endpoint, user_id, tenant_id),
    )
