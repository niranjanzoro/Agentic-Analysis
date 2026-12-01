from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.config import get_settings
from app.logging_config import configure_logging
from app.runtime import build_analytics_request_orchestrator
from app.security_limits import RequestSizeLimitMiddleware


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    application.state.settings = settings
    application.state.text_request_handler = build_analytics_request_orchestrator(settings)
    try:
        yield
    finally:
        await _cleanup_resources(application)


async def _cleanup_resources(application: FastAPI) -> None:
    """Safely close initialized providers and clients on shutdown (idempotent)."""
    handler = getattr(application.state, "text_request_handler", None)
    for attr in ("_persistence_provider", "_language_model_provider"):
        provider = getattr(handler, attr, None) if handler is not None else None
        if provider is None:
            continue
        aclose = getattr(provider, "aclose", None)
        if callable(aclose):
            try:
                await aclose()
            except Exception:
                pass
            continue
        close = getattr(provider, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
    application.state.text_request_handler = None

settings = get_settings()
configure_logging(settings)

app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)
app.add_middleware(RequestSizeLimitMiddleware, max_body_bytes=settings.max_request_body_bytes)
app.include_router(router)
