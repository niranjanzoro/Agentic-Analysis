from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router
from app.config import get_settings
from app.providers.development_auth import DevelopmentAuthenticationProvider
from app.security import IdentityService


def test_register_once_with_enterprise_token_then_login_directly(monkeypatch, tmp_path) -> None:
    db_file = tmp_path / "accounts.db"
    monkeypatch.setenv("DEV_AUTH_TOKEN", "enterprise-secret-token")
    monkeypatch.setenv("LOCAL_AUTH_SECRET", "test-local-auth-secret-32-bytes-long!")
    monkeypatch.setenv("PERSISTENCE_PROVIDER", "app.providers.sqlalchemy_persistence:SQLAlchemyPersistenceProvider")
    monkeypatch.setenv("PERSISTENCE_DSN", f"sqlite:///{db_file.as_posix()}")
    get_settings.cache_clear()
    app = FastAPI()
    app.include_router(router)
    app.state.identity_service = IdentityService(
        DevelopmentAuthenticationProvider(),
        {
            "environment": "development",
            "token": "enterprise-secret-token",
            "user": {"user_id": "dev-user", "tenant_id": "tenant-1", "roles": [{"role_id": "reader"}]},
        },
    )
    client = TestClient(app)

    # Wrong enterprise token cannot register
    bad_reg = client.post(
        "/auth/register",
        json={"username": "niranjan", "password": "password123", "enterprise_token": "wrong-token"},
    )
    assert bad_reg.status_code == 401

    # Valid enterprise token creates account and returns session JWT
    reg = client.post(
        "/auth/register",
        json={"username": "niranjan", "password": "password123", "enterprise_token": "enterprise-secret-token"},
    )
    assert reg.status_code == 200
    assert reg.json()["user_id"] == "niranjan"
    assert reg.json()["access_token"]

    # Login with username + password without enterprise token
    login = client.post(
        "/auth/login",
        json={"username": "niranjan", "password": "password123"},
    )
    assert login.status_code == 200
    assert login.json()["access_token"]

    # Simulated app restart: new FastAPI instance still authenticates persisted account
    restarted_app = FastAPI()
    restarted_app.include_router(router)
    restarted_client = TestClient(restarted_app)
    restarted_login = restarted_client.post(
        "/auth/login",
        json={"username": "niranjan", "password": "password123"},
    )
    assert restarted_login.status_code == 200
    assert restarted_login.json()["user_id"] == "niranjan"
    assert restarted_login.json()["boot_id"]

    # Old session token from a previous server boot_id is rejected
    from app.services.local_accounts import mint_session_token, verify_session_token
    from app.contracts.security import User

    stale = mint_session_token(
        User(user_id="niranjan", tenant_id="tenant-1"),
        secret="test-local-auth-secret-32-bytes-long!",
        boot_id="old-boot-id",
    )
    assert (
        verify_session_token(
            stale,
            secret="test-local-auth-secret-32-bytes-long!",
            expected_boot_id=restarted_login.json()["boot_id"],
        )
        is None
    )


def test_login_rate_limiter_blocks_after_five_failures(monkeypatch, tmp_path) -> None:
    db_file = tmp_path / "throttle.db"
    monkeypatch.setenv("LOCAL_AUTH_SECRET", "test-local-auth-secret-32-bytes-long!")
    monkeypatch.setenv("PERSISTENCE_PROVIDER", "app.providers.sqlalchemy_persistence:SQLAlchemyPersistenceProvider")
    monkeypatch.setenv("PERSISTENCE_DSN", f"sqlite:///{db_file.as_posix()}")
    get_settings.cache_clear()
    try:
        app = FastAPI()
        app.include_router(router)
        client = TestClient(app)
        for _ in range(5):
            resp = client.post("/auth/login", json={"username": "alice", "password": "wrong"})
            assert resp.status_code == 401
        blocked = client.post("/auth/login", json={"username": "alice", "password": "wrong"})
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers
    finally:
        get_settings.cache_clear()


def test_local_auth_fails_closed_when_signing_secret_missing(monkeypatch) -> None:
    monkeypatch.setenv("LOCAL_AUTH_SECRET", "")
    monkeypatch.setenv("MCP_CONTEXT_SIGNING_KEY", "")
    monkeypatch.setenv("MCP_SERVICE_TOKEN", "")
    monkeypatch.setenv("DEV_AUTH_TOKEN", "enterprise-secret-token")
    get_settings.cache_clear()
    try:
        app = FastAPI()
        app.include_router(router)
        app.state.identity_service = IdentityService(
            DevelopmentAuthenticationProvider(),
            {
                "environment": "development",
                "token": "enterprise-secret-token",
                "user": {"user_id": "dev-user", "tenant_id": "tenant-1", "roles": [{"role_id": "reader"}]},
            },
        )
        client = TestClient(app)
        reg = client.post(
            "/auth/register",
            json={"username": "niranjan2", "password": "password123", "enterprise_token": "enterprise-secret-token"},
        )
        assert reg.status_code == 503
        assert reg.json()["detail"]["code"] == "local_auth_configuration_error"
    finally:
        get_settings.cache_clear()
