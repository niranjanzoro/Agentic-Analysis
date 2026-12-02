from __future__ import annotations

import fnmatch
import hmac
import json
import os
import time
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from typing import Any

import jwt
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import Tool as MCPTool
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from data_access import ConnectorSettings, DataAccessError, SourceAccess, load_source_access

_current_user_context_token: ContextVar[str | None] = ContextVar(
    "mcp_user_context_token", default=None
)

_ASYMMETRIC_ALGS: frozenset[str] = frozenset({"RS256", "ES256"})
_ALLOWED_ALGS: frozenset[str] = frozenset({"RS256", "ES256", "HS256"})

_DEFAULT_TOOL_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "list_applications": ("data.discover_applications", "data.*", "*"),
    "list_capabilities": ("data.read_metadata", "data.*", "*"),
    "discover_schema": ("data.read_metadata", "data.*", "*"),
    "get_table_metadata": ("data.read_metadata", "data.*", "*"),
    "get_column_metadata": ("data.read_metadata", "data.*", "*"),
    "get_relationship_metadata": ("data.read_metadata", "data.*", "*"),
    "execute_query": ("analytics.read_query", "data.execute_query", "analytics.*", "data.*", "*"),
}


class JtiReplayCache:
    """Bounded per-worker JTI replay cache (single-replica; multi-replica needs shared store)."""

    def __init__(self, max_entries: int = 10_000) -> None:
        self._max_entries = max_entries
        self._entries: dict[str, float] = {}
        self._lock = Lock()

    def check_and_record(self, jti: str, exp: float) -> bool:
        now = time.time()
        with self._lock:
            if jti in self._entries and self._entries[jti] > now:
                return False
            if len(self._entries) >= self._max_entries:
                expired = [k for k, v in self._entries.items() if v <= now]
                for k in expired:
                    del self._entries[k]
                if len(self._entries) >= self._max_entries:
                    # Fail closed rather than evicting unexpired JTIs (prevents replay-by-eviction).
                    return False
            self._entries[jti] = exp
            return True


@contextmanager
def user_context_scope(token: str | None) -> Any:
    """Bind a signed user-context token to the current async/sync execution context."""
    reset_token = _current_user_context_token.set(token)
    try:
        yield
    finally:
        _current_user_context_token.reset(reset_token)


def validate_server_auth_settings(settings: ConnectorSettings) -> None:
    """Fail closed if production attempts to disable auth or user context, or runs multi-worker."""
    for worker_env in ("WEB_CONCURRENCY", "UVICORN_WORKERS"):
        raw_workers = os.environ.get(worker_env, "").strip()
        if raw_workers.isdigit() and int(raw_workers) > 1:
            raise ValueError(
                f"{worker_env}={raw_workers} is unsupported with single-process JtiReplayCache; run with 1 worker."
            )
    if settings.app_env.strip().casefold() == "production" and (
        not settings.mcp_require_auth or not settings.mcp_require_user_context
    ):
        raise ValueError("MCP authentication and user context cannot be disabled in production.")


def verify_service_token(auth_header: str | None, settings: ConnectorSettings) -> bool:
    """Verify the service-to-service Bearer token using constant-time comparison."""
    if not settings.mcp_require_auth:
        return True
    if not settings.mcp_service_token:
        return False
    if not auth_header:
        return False
    scheme, separator, credential = auth_header.partition(" ")
    if not separator or scheme.casefold() != "bearer" or not credential.strip():
        return False
    return hmac.compare_digest(credential.strip(), settings.mcp_service_token)


def _public_keys_map(settings: ConnectorSettings) -> dict[str, str]:
    raw = settings.mcp_context_public_keys_json.strip()
    if not raw or raw == "{}":
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        return {}
    return {str(k): str(v) for k, v in parsed.items() if k and v}


def verify_user_context_token(
    token: str | None,
    settings: ConnectorSettings,
    *,
    replay_cache: JtiReplayCache | None = None,
    consume_jti: bool = True,
) -> dict[str, Any]:
    """Verify the signed, short-lived, audience-bound end-user context JWT."""
    if not settings.mcp_require_user_context:
        return {"sub": "local-test", "tenant_id": "default", "roles": ["admin"], "permissions": ["*"]}
    public_keys = _public_keys_map(settings)
    if not token or (not public_keys and not settings.mcp_context_signing_key):
        raise DataAccessError(
            "unauthorized_context",
            "A valid signed user context token is required.",
        )

    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as error:
        raise DataAccessError("invalid_context", "User context token header is invalid.") from error

    alg = header.get("alg")
    configured_algs = {
        a.strip() for a in settings.mcp_context_allowed_algorithms.split(",") if a.strip()
    } & _ALLOWED_ALGS
    if public_keys:
        allowed_algs = list(configured_algs & _ASYMMETRIC_ALGS)
        kid = header.get("kid")
        if not isinstance(kid, str) or kid not in public_keys:
            raise DataAccessError("invalid_context", "Unknown signing key identifier.")
        verification_key = public_keys[kid]
    else:
        allowed_algs = list(configured_algs & {"HS256"})
        verification_key = settings.mcp_context_signing_key

    if not isinstance(alg, str) or alg not in allowed_algs:
        raise DataAccessError("invalid_context", "User context token uses a disallowed algorithm.")

    expected_audience = settings.mcp_context_audience or settings.mcp_server_id or None
    try:
        options: dict[str, Any] = {"require": ["sub", "tenant_id", "exp", "iat", "iss", "aud", "jti"]}
        if expected_audience is None:
            options["verify_aud"] = False
        claims = jwt.decode(
            token,
            verification_key,
            algorithms=allowed_algs,
            issuer=settings.mcp_context_issuer,
            audience=expected_audience,
            leeway=settings.mcp_context_clock_skew_seconds,
            options=options,
        )
    except jwt.ExpiredSignatureError as error:
        raise DataAccessError("expired_context", "User context token has expired.") from error
    except jwt.ImmatureSignatureError as error:
        raise DataAccessError("invalid_context", "User context token is not yet valid.") from error
    except jwt.InvalidTokenError as error:
        raise DataAccessError("invalid_context", "User context token is invalid.") from error

    sub = claims.get("sub")
    tenant_id = claims.get("tenant_id")
    aud = claims.get("aud")
    jti = claims.get("jti")
    exp = claims.get("exp")
    if not isinstance(sub, str) or not sub.strip():
        raise DataAccessError("invalid_context", "User context token missing subject.")
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise DataAccessError("invalid_context", "User context token missing tenant.")
    if not aud:
        raise DataAccessError("invalid_context", "User context token missing audience.")
    if not isinstance(jti, str) or not jti.strip():
        raise DataAccessError("invalid_context", "User context token missing jti.")
    if consume_jti and replay_cache is not None:
        if not replay_cache.check_and_record(jti, float(exp or 0)):
            raise DataAccessError("replayed_context", "User context token has already been used.")
    return dict(claims)


def _tool_permission_requirements(settings: ConnectorSettings) -> dict[str, tuple[str, ...]]:
    requirements = dict(_DEFAULT_TOOL_PERMISSIONS)
    raw = settings.mcp_tool_permissions_json.strip()
    if raw and raw != "{}":
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            for tool_name, patterns in parsed.items():
                if isinstance(tool_name, str) and isinstance(patterns, list):
                    requirements[tool_name] = tuple(str(p) for p in patterns)
    return requirements


def is_tool_authorized(
    tool_name: str,
    claims: Mapping[str, Any],
    settings: ConnectorSettings,
) -> bool:
    if not settings.mcp_require_user_context:
        return True
    requirements = _tool_permission_requirements(settings)
    required_patterns = requirements.get(tool_name)
    if not required_patterns:
        return False
    raw_permissions = claims.get("permissions", [])
    permissions = [str(item) for item in raw_permissions] if isinstance(raw_permissions, list) else []
    raw_roles = claims.get("roles", [])
    roles = [str(item) for item in raw_roles] if isinstance(raw_roles, list) else []
    if "admin" in roles and "*" in required_patterns:
        return True
    for granted in permissions:
        for required in required_patterns:
            if fnmatch.fnmatchcase(required, granted) or granted == required:
                return True
    return False


def authorize_tool_call(
    tool_name: str,
    claims: Mapping[str, Any],
    settings: ConnectorSettings,
) -> None:
    """Enforce per-tool authorization from verified user context claims (deny-by-default)."""
    if not is_tool_authorized(tool_name, claims, settings):
        raise DataAccessError("forbidden_tool", "User context is not authorized for this tool.")


class MCPAuthMiddleware(BaseHTTPMiddleware):
    """Enforce service-to-service Bearer auth and propagate signed user context."""

    def __init__(self, app: Any, settings: ConnectorSettings) -> None:
        super().__init__(app)
        self._settings = settings

    async def dispatch(self, request: Request, call_next: Callable[[Request], Any]) -> Response:
        if not verify_service_token(request.headers.get("authorization"), self._settings):
            return JSONResponse(
                {"ok": False, "error": {"code": "unauthorized", "message": "Valid service credentials are required."}},
                status_code=401,
            )
        user_context = request.headers.get("x-mcp-user-context")
        with user_context_scope(user_context):
            return await call_next(request)


def build_server(access: SourceAccess, settings: ConnectorSettings) -> FastMCP:
    """Build an MCP server from a generic source-access implementation."""
    validate_server_auth_settings(settings)
    replay_cache = JtiReplayCache()
    server = FastMCP(
        "Demonstration data connector",
        host=settings.mcp_host,
        port=settings.mcp_port,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[value.strip() for value in settings.mcp_allowed_hosts.split(",") if value.strip()],
        ),
    )

    @server.tool()
    def list_applications() -> dict[str, Any]:
        """Discover the application data sources registered with this server."""
        return _call("list_applications", settings, replay_cache, access.list_applications)

    @server.tool()
    def list_capabilities(application_id: str) -> dict[str, Any]:
        """Discover supported operations for a dynamically selected application."""
        return _call("list_capabilities", settings, replay_cache, access.list_capabilities, application_id)

    @server.tool()
    def discover_schema(application_id: str) -> dict[str, Any]:
        """Discover tables and structural metadata for an application."""
        return _call("discover_schema", settings, replay_cache, access.discover_schema, application_id)

    @server.tool()
    def get_table_metadata(application_id: str, table_id: str) -> dict[str, Any]:
        """Return metadata for a table identified by runtime discovery."""
        return _call("get_table_metadata", settings, replay_cache, access.get_table_metadata, application_id, table_id)

    @server.tool()
    def get_column_metadata(application_id: str, table_id: str) -> dict[str, Any]:
        """Return column metadata for a discovered table."""
        return _call("get_column_metadata", settings, replay_cache, access.get_column_metadata, application_id, table_id)

    @server.tool()
    def get_relationship_metadata(application_id: str, table_id: str | None = None) -> dict[str, Any]:
        """Return discovered relationship metadata, optionally scoped to one table."""
        return _call("get_relationship_metadata", settings, replay_cache, access.get_relationship_metadata, application_id, table_id)

    @server.tool()
    def execute_query(
        application_id: str,
        query: str,
        parameters: dict[str, Any] | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Validate and execute a bounded, read-only query against one registered source."""
        return _call("execute_query", settings, replay_cache, access.execute_query, application_id, query, parameters, limit)

    async def filtered_list_tools() -> list[MCPTool]:
        try:
            claims = verify_user_context_token(
                _current_user_context_token.get(),
                settings,
                replay_cache=replay_cache,
                consume_jti=False,
            )
        except DataAccessError:
            return []
        all_tools = await server.list_tools()
        return [tool for tool in all_tools if is_tool_authorized(tool.name, claims, settings)]

    server._mcp_server.list_tools()(filtered_list_tools)  # type: ignore[no-untyped-call]
    return server


def build_http_app(access: SourceAccess, settings: ConnectorSettings) -> Starlette:
    """Build the authenticated Starlette ASGI app for Streamable HTTP transport."""
    validate_server_auth_settings(settings)
    mcp_server = build_server(access, settings)
    app = mcp_server.streamable_http_app()
    app.add_middleware(MCPAuthMiddleware, settings=settings)
    return app


def _call(
    tool_name: str,
    settings: ConnectorSettings,
    replay_cache: JtiReplayCache,
    function: Callable[..., dict[str, Any]],
    *args: Any,
) -> dict[str, Any]:
    try:
        claims = verify_user_context_token(
            _current_user_context_token.get(),
            settings,
            replay_cache=replay_cache,
            consume_jti=True,
        )
        authorize_tool_call(tool_name, claims, settings)
        return function(*args)
    except DataAccessError as error:
        return error.as_payload()
    except Exception:
        return DataAccessError("metadata_access_failed", "The requested metadata operation failed.").as_payload()


if __name__ == "__main__":
    configuration = ConnectorSettings()
    http_app = build_http_app(load_source_access(configuration), configuration)
    uvicorn.run(http_app, host=configuration.mcp_host, port=configuration.mcp_port)
