from collections.abc import AsyncIterator
from typing import cast

from fastapi import Depends, HTTPException, Request
from pydantic import ValidationError

from app.config import Settings, get_settings
from app.contracts.security import Policy, User
from app.providers.interfaces import LanguageModelProvider
from app.providers.language_model import load_language_model_provider
from app.providers.speech import (
    load_speech_to_text_provider,
    load_text_to_speech_provider,
)
from app.security import (
    AuthenticationError,
    AuthenticationUnavailable,
    IdentityService,
    PolicyAuthorizationService,
    load_authentication_provider,
    load_secret_provider,
    resolve_secret_references,
)
from app.security_limits import TenantConcurrencyLimiter, TenantRateLimiter
from app.services.health import HealthService
from app.services.local_accounts import get_server_boot_id, verify_session_token
from app.services.mcp_data import MCPDataService
from app.services.voice import UserRequestService


def get_health_service(settings: Settings = Depends(get_settings)) -> HealthService:
    return HealthService(settings)


def get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "unavailable")


def get_mcp_data_service(settings: Settings = Depends(get_settings)) -> MCPDataService:
    return MCPDataService(settings)


def get_language_model_provider(
    request: Request, settings: Settings = Depends(get_settings)
) -> LanguageModelProvider:
    """Return the configured replaceable LLM adapter for application composition."""
    configured = getattr(request.app.state, "language_model_provider", None)
    if configured is not None:
        if not callable(getattr(configured, "generate", None)):
            raise HTTPException(status_code=503, detail="Invalid language-model provider.")
        return cast(LanguageModelProvider, configured)
    provider = load_language_model_provider(settings.language_model_provider)
    request.app.state.language_model_provider = provider
    return provider


def get_user_request_service(
    request: Request, settings: Settings = Depends(get_settings)
) -> UserRequestService:
    configured = getattr(request.app.state, "user_request_service", None)
    if isinstance(configured, UserRequestService):
        return configured
    handler = getattr(request.app.state, "text_request_handler", None)
    if handler is None or not callable(getattr(handler, "handle", None)):
        raise HTTPException(
            status_code=503,
            detail={
                "code": "analytics_handler_unavailable",
                "message": "The shared typed-request handler has not been configured.",
            },
        )
    try:
        service = UserRequestService(
            handler,
            load_speech_to_text_provider(settings),
            load_text_to_speech_provider(settings),
            timeout_seconds=settings.voice_timeout_seconds,
            max_audio_bytes=settings.voice_max_audio_bytes,
            speech_to_text_options=settings.speech_to_text_options,
            text_to_speech_options=settings.text_to_speech_options,
            output_media_type=settings.voice_output_media_type,
        )
    except (TypeError, ValueError) as error:
        raise HTTPException(
            status_code=503,
            detail={"code": "speech_provider_configuration_error", "message": str(error)},
        ) from error
    request.app.state.user_request_service = service
    return service


def get_optional_local_auth_secret(settings: Settings) -> str | None:
    secret = (
        settings.local_auth_secret
        or settings.mcp_context_signing_key
        or settings.mcp_service_token
    ).strip()
    if len(secret) < 32:
        return None
    return secret


def get_local_auth_secret(settings: Settings) -> str:
    secret = get_optional_local_auth_secret(settings)
    if secret is None:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "local_auth_configuration_error",
                "message": "Local session signing secret is missing or too short (minimum 32 characters).",
            },
        )
    return secret


async def get_identity_service(request: Request, settings: Settings) -> IdentityService:
    identity_service = getattr(request.app.state, "identity_service", None)
    if identity_service is not None:
        return cast(IdentityService, identity_service)
    try:
        provider = getattr(request.app.state, "authentication_provider", None)
        if provider is None:
            provider = load_authentication_provider(settings.authentication_provider)
        secret_provider = getattr(request.app.state, "secret_provider", None)
        if secret_provider is None:
            secret_provider = load_secret_provider(settings.secret_provider)
        options = resolve_secret_references(settings.authentication_options, secret_provider)
        options["environment"] = settings.app_env
        if settings.oidc_provider_url and "issuer_url" not in options:
            options["issuer_url"] = settings.oidc_provider_url
        if settings.oidc_client_id and "client_id" not in options:
            options["client_id"] = settings.oidc_client_id
        if settings.oidc_audience and "audience" not in options:
            options["audience"] = settings.oidc_audience
        if settings.oidc_jwks_url and "jwks_url" not in options:
            options["jwks_url"] = settings.oidc_jwks_url
        if settings.oidc_tenant_claim and "tenant_claim" not in options:
            options["tenant_claim"] = settings.oidc_tenant_claim
        identity_service = IdentityService(provider, options)
        request.app.state.identity_service = identity_service
        return identity_service
    except (TypeError, ValueError, ValidationError) as error:
        raise HTTPException(
            status_code=503,
            detail={"code": "authentication_configuration_error", "message": str(error)},
        ) from error


async def get_current_user(request: Request, settings: Settings = Depends(get_settings)) -> User:
    authorization = request.headers.get("authorization", "")
    scheme, separator, credential = authorization.partition(" ")
    if not separator or scheme.casefold() != "bearer" or not credential.strip():
        raise HTTPException(
            status_code=401,
            headers={"WWW-Authenticate": "Bearer"},
            detail={
                "code": "authentication_required",
                "message": "A bearer credential is required.",
            },
        )
    token = credential.strip()
    local_secret = get_optional_local_auth_secret(settings)
    user = (
        verify_session_token(token, secret=local_secret, expected_boot_id=get_server_boot_id())
        if local_secret
        else None
    )
    if user is None:
        identity_service = await get_identity_service(request, settings)
        try:
            user = await identity_service.authenticate(token)
        except AuthenticationError as error:
            status = 401 if not isinstance(error, AuthenticationUnavailable) else 503
            raise HTTPException(
                status_code=status,
                headers={"WWW-Authenticate": "Bearer"} if status == 401 else None,
                detail={
                    "code": "invalid_credential" if status == 401 else "identity_provider_unavailable",
                    "message": str(error),
                },
            ) from error
    limiter = getattr(request.app.state, "rate_limiter", None)
    if not isinstance(limiter, TenantRateLimiter):
        limiter = TenantRateLimiter(
            max_requests=settings.rate_limit_requests_per_minute,
            window_seconds=settings.rate_limit_window_seconds,
        )
        request.app.state.rate_limiter = limiter
    limiter.check_and_record(user.tenant_id, user.user_id)
    return user


async def enforce_concurrency_limit(
    request: Request,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> AsyncIterator[None]:
    limiter = getattr(request.app.state, "concurrency_limiter", None)
    if not isinstance(limiter, TenantConcurrencyLimiter):
        limiter = TenantConcurrencyLimiter(
            max_concurrent_per_tenant=settings.max_concurrent_requests_per_tenant
        )
        request.app.state.concurrency_limiter = limiter
    limiter.acquire(user.tenant_id)
    try:
        yield
    finally:
        limiter.release(user.tenant_id)


def get_authorization_service(
    request: Request, settings: Settings = Depends(get_settings)
) -> PolicyAuthorizationService:
    configured = getattr(request.app.state, "authorization_service", None)
    if isinstance(configured, PolicyAuthorizationService):
        return configured
    try:
        service = PolicyAuthorizationService(
            [Policy.model_validate(item) for item in settings.authorization_policies]
        )
    except (TypeError, ValueError, ValidationError) as error:
        raise HTTPException(
            status_code=503,
            detail={"code": "authorization_configuration_error", "message": str(error)},
        ) from error
    request.app.state.authorization_service = service
    return service
