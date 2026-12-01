from __future__ import annotations

from typing import Any

from app.config import Settings
from app.contracts.health import HealthResponse


class HealthService:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def get_status(self) -> HealthResponse:
        return HealthResponse(status="ok", service=self._settings.app_name)

    def get_readiness(self, app_state: Any = None) -> tuple[bool, dict[str, Any]]:
        checks: dict[str, str] = {}
        ready = True

        # 1. Persistence check
        handler = getattr(app_state, "text_request_handler", None) if app_state is not None else None
        persistence = getattr(handler, "_persistence_provider", None) if handler is not None else None
        if persistence is not None and callable(getattr(persistence, "ping", None)):
            ok = bool(persistence.ping())
            checks["persistence"] = "ok" if ok else "unavailable"
            if not ok:
                ready = False
        elif persistence is not None:
            checks["persistence"] = "ok"
        else:
            checks["persistence"] = "not_initialized"
            ready = False

        # 2. MCP configuration check
        try:
            urls = self._settings.mcp_server_urls
            checks["mcp"] = "configured" if urls else "empty"
        except Exception:
            checks["mcp"] = "invalid_config"
            ready = False

        # 3. Authentication configuration check
        if self._settings.authentication_provider.strip().casefold() == "disabled":
            checks["auth"] = "disabled"
        else:
            checks["auth"] = "configured"

        return ready, {
            "status": "ready" if ready else "not_ready",
            "service": self._settings.app_name,
            "checks": checks,
        }
