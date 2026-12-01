from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router
from app.config import Settings
from app.contracts.security import Policy, Role, User
from app.dependencies import get_authorization_service, get_current_user, get_mcp_data_service
from app.security import PolicyAuthorizationService
from app.security_limits import RequestSizeLimitMiddleware, TenantConcurrencyLimiter, TenantRateLimiter
from app.services.sensitive_data import collect_sensitive_fields_from_schema, redact_rows


def test_rate_limiter_isolates_tenants_and_enforces_limit() -> None:
    limiter = TenantRateLimiter(max_requests=2, window_seconds=60)
    limiter.check_and_record("tenant-a", "u1")
    limiter.check_and_record("tenant-a", "u1")
    with pytest.raises(Exception) as exc_info:
        limiter.check_and_record("tenant-a", "u1")
    assert getattr(exc_info.value, "status_code", None) == 429

    # Burst in tenant-a does not starve tenant-b
    limiter.check_and_record("tenant-b", "u1")


def test_concurrency_limiter_isolates_tenants() -> None:
    conc = TenantConcurrencyLimiter(max_concurrent_per_tenant=1)
    conc.acquire("tenant-a")
    with pytest.raises(Exception) as exc_info:
        conc.acquire("tenant-a")
    assert getattr(exc_info.value, "status_code", None) == 429
    # tenant-b unaffected
    conc.acquire("tenant-b")
    conc.release("tenant-a")
    conc.release("tenant-b")


def test_request_size_limit_middleware_rejects_oversized_body() -> None:
    app = FastAPI()
    app.add_middleware(RequestSizeLimitMiddleware, max_body_bytes=1024)
    app.include_router(router)
    client = TestClient(app)
    oversized = '{"text": "' + ("x" * 2048) + '"}'
    response = client.post("/requests", content=oversized, headers={"Content-Type": "application/json"})
    assert response.status_code == 413


def test_sensitive_data_redaction_and_schema_policy() -> None:
    fields = [
        {"id": "department", "type": "VARCHAR"},
        {"id": "api_token", "type": "VARCHAR"},
        {"id": "home_address", "type": "VARCHAR", "sensitive": True},
    ]
    sensitive = collect_sensitive_fields_from_schema(fields, sensitive_patterns=["custom_secret"])
    assert "api_token" in sensitive
    assert "home_address" in sensitive
    assert "department" not in sensitive

    rows = [{"department": "eng", "api_token": "tok-123", "home_address": "123 Main St", "custom_secret": "xyz"}]
    redacted = redact_rows(rows, sensitive_fields=sensitive, sensitive_patterns=["custom_secret"])
    assert redacted[0]["department"] == "eng"
    assert redacted[0]["api_token"] == "[REDACTED]"
    assert redacted[0]["home_address"] == "[REDACTED]"
    assert redacted[0]["custom_secret"] == "[REDACTED]"
