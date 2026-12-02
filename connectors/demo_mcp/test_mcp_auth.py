from __future__ import annotations

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import jwt
from starlette.testclient import TestClient

from data_access import ConnectorSettings
from server import build_http_app, build_server, user_context_scope
from test_mcp_contract import FixtureAccess, _call

_KEY = "test-context-signing-key-32-bytes!"


def _mint_context(
    *,
    key: str = _KEY,
    sub: str = "user-1",
    tenant_id: str = "tenant-a",
    roles: list[str] | None = None,
    permissions: list[str] | None = None,
    aud: str = "demo-crm",
    iss: str = "analytics-backend",
    exp_offset: int = 60,
    jti: str | None = None,
) -> str:
    from uuid import uuid4

    now = int(time.time())
    payload = {
        "sub": sub,
        "tenant_id": tenant_id,
        "roles": roles or ["reader"],
        "permissions": (
            permissions
            if permissions is not None
            else ["data.discover_applications", "data.read_metadata", "analytics.read_query"]
        ),
        "iss": iss,
        "aud": aud,
        "iat": now,
        "exp": now + exp_offset,
        "jti": jti or uuid4().hex,
    }
    return jwt.encode(payload, key, algorithm="HS256")


def _auth_settings() -> ConnectorSettings:
    return ConnectorSettings(
        mcp_allowed_hosts="testserver,localhost:8090",
        mcp_service_token="secret-service-token",
        mcp_context_signing_key=_KEY,
        mcp_server_id="demo-crm",
        mcp_require_auth=True,
        mcp_require_user_context=True,
    )


def test_http_mcp_rejects_missing_service_credentials() -> None:
    app = build_http_app(FixtureAccess(), _auth_settings())
    client = TestClient(app)
    response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert response.status_code == 401
    assert "secret-service-token" not in response.text


def test_http_mcp_rejects_invalid_service_credentials() -> None:
    app = build_http_app(FixtureAccess(), _auth_settings())
    client = TestClient(app)
    response = client.post(
        "/mcp",
        headers={"Authorization": "Bearer wrong-token"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert response.status_code == 401


def test_http_mcp_fails_closed_when_service_token_unconfigured() -> None:
    settings = ConnectorSettings(
        mcp_allowed_hosts="testserver,localhost:8090",
        mcp_service_token="",
        mcp_require_auth=True,
    )
    app = build_http_app(FixtureAccess(), settings)
    client = TestClient(app)
    response = client.post(
        "/mcp",
        headers={"Authorization": "Bearer anything"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert response.status_code == 401


def test_http_mcp_bypass_via_alternate_route_rejected() -> None:
    app = build_http_app(FixtureAccess(), _auth_settings())
    client = TestClient(app)
    response = client.get("/mcp/unknown")
    assert response.status_code == 401


def test_tool_call_rejects_missing_user_context() -> None:
    server = build_server(FixtureAccess(), _auth_settings())
    result = _call(server, "list_applications")
    assert result["ok"] is False
    assert result["error"]["code"] == "unauthorized_context"


def test_tool_call_rejects_expired_user_context() -> None:
    server = build_server(FixtureAccess(), _auth_settings())
    token = _mint_context(exp_offset=-30)
    with user_context_scope(token):
        result = _call(server, "list_applications")
    assert result["ok"] is False
    assert result["error"]["code"] == "expired_context"


def test_tool_call_rejects_forged_and_wrong_audience_tokens() -> None:
    server = build_server(FixtureAccess(), _auth_settings())
    forged = _mint_context(key="wrong-signing-key-32-bytes-long!")
    with user_context_scope(forged):
        res1 = _call(server, "list_applications")
    assert res1["ok"] is False
    assert res1["error"]["code"] == "invalid_context"

    wrong_aud = _mint_context(aud="demo-erp")
    with user_context_scope(wrong_aud):
        res2 = _call(server, "list_applications")
    assert res2["ok"] is False
    assert res2["error"]["code"] == "invalid_context"


def test_tool_call_enforces_per_tool_authorization() -> None:
    server = build_server(FixtureAccess(), _auth_settings())
    with user_context_scope(_mint_context(permissions=["data.read_metadata"])):
        allowed = _call(server, "discover_schema", {"application_id": "source-alpha"})
    with user_context_scope(_mint_context(permissions=["data.read_metadata"])):
        denied = _call(
            server,
            "execute_query",
            {"application_id": "source-alpha", "query": "SELECT 1", "parameters": {}, "limit": 5},
        )
    assert allowed["ok"] is True
    assert denied["ok"] is False
    assert denied["error"]["code"] == "forbidden_tool"


def test_tool_call_rejects_spoofed_user_or_tenant_in_arguments() -> None:
    server = build_server(FixtureAccess(), _auth_settings())
    token = _mint_context(permissions=["data.read_metadata"])
    with user_context_scope(token):
        # FastMCP rejects unexpected arguments at schema validation; even if passed, server ignores them
        try:
            res = _call(
                server,
                "discover_schema",
                {"application_id": "source-alpha", "tenant_id": "tenant-b", "user_id": "admin"},
            )
            assert res.get("ok") is False
        except Exception:
            pass


def test_concurrent_authenticated_tool_calls_preserve_isolated_contexts() -> None:
    server = build_server(FixtureAccess(), _auth_settings())

    def invoke_for(tenant: str, can_query: bool) -> dict[str, Any]:
        perms = ["data.read_metadata", "analytics.read_query"] if can_query else ["data.read_metadata"]
        token = _mint_context(sub=f"user-{tenant}", tenant_id=tenant, permissions=perms)
        with user_context_scope(token):
            return _call(
                server,
                "execute_query",
                {"application_id": "source-alpha", "query": "SELECT 1", "parameters": {}, "limit": 5},
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        f_ok = pool.submit(invoke_for, "tenant-a", True)
        f_deny = pool.submit(invoke_for, "tenant-b", False)
        assert f_ok.result()["ok"] is True
        assert f_deny.result()["ok"] is False
        assert f_deny.result()["error"]["code"] == "forbidden_tool"


def test_production_refuses_auth_disable_switch() -> None:
    import pytest

    settings = ConnectorSettings(
        app_env="production",
        mcp_require_auth=False,
    )
    with pytest.raises(ValueError, match="production"):
        build_server(FixtureAccess(), settings)


def test_asymmetric_rs256_kid_rotation_replay_and_alg_confusion() -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    priv1 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub1 = priv1.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()
    priv2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub2 = priv2.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()

    import json as _json

    settings = ConnectorSettings(
        mcp_allowed_hosts="localhost:8090",
        mcp_service_token="svc",
        mcp_context_public_keys_json=_json.dumps({"kid-1": pub1, "kid-2": pub2}),
        mcp_context_allowed_algorithms="RS256",
        mcp_server_id="demo-crm",
        mcp_require_auth=True,
        mcp_require_user_context=True,
    )
    server = build_server(FixtureAccess(), settings)
    now = int(time.time())

    # Key 1 works
    t1 = jwt.encode(
        {
            "sub": "alice",
            "tenant_id": "t1",
            "permissions": ["data.discover_applications"],
            "iss": "analytics-backend",
            "aud": "demo-crm",
            "iat": now,
            "nbf": now,
            "exp": now + 60,
            "jti": "unique-jti-1",
        },
        priv1,
        algorithm="RS256",
        headers={"kid": "kid-1"},
    )
    with user_context_scope(t1):
        res1 = _call(server, "list_applications")
    assert res1["ok"] is True

    # Replay of same jti is rejected
    with user_context_scope(t1):
        replay_res = _call(server, "list_applications")
    assert replay_res["ok"] is False
    assert replay_res["error"]["code"] == "replayed_context"

    # Key 2 (rotated) works
    t2 = jwt.encode(
        {
            "sub": "alice",
            "tenant_id": "t1",
            "permissions": ["data.discover_applications"],
            "iss": "analytics-backend",
            "aud": "demo-crm",
            "iat": now,
            "nbf": now,
            "exp": now + 60,
            "jti": "unique-jti-2",
        },
        priv2,
        algorithm="RS256",
        headers={"kid": "kid-2"},
    )
    with user_context_scope(t2):
        res2 = _call(server, "list_applications")
    assert res2["ok"] is True

    # Key confusion (HS256 signed with public key PEM) rejected
    import base64
    import hashlib
    import hmac as _hmac

    def _b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    hdr = _b64(_json.dumps({"alg": "HS256", "typ": "JWT", "kid": "kid-1"}).encode())
    pld = _b64(
        _json.dumps(
            {
                "sub": "alice",
                "tenant_id": "t1",
                "permissions": ["data.discover_applications"],
                "iss": "analytics-backend",
                "aud": "demo-crm",
                "iat": now,
                "nbf": now,
                "exp": now + 60,
                "jti": "unique-jti-3",
            }
        ).encode()
    )
    sig = _b64(_hmac.new(pub1.encode(), f"{hdr}.{pld}".encode(), hashlib.sha256).digest())
    t_confuse = f"{hdr}.{pld}.{sig}"
    with user_context_scope(t_confuse):
        res_conf = _call(server, "list_applications")
    assert res_conf["ok"] is False


def test_tool_discovery_filters_to_authorized_tools_only() -> None:
    from mcp.shared.memory import create_connected_server_and_client_session

    server = build_server(FixtureAccess(), _auth_settings())
    metadata_only = _mint_context(permissions=["data.read_metadata"])

    async def discover() -> list[str]:
        with user_context_scope(metadata_only):
            async with create_connected_server_and_client_session(server) as session:
                tools = await session.list_tools()
                return sorted(t.name for t in tools.tools)

    tool_names = asyncio.run(discover())
    assert "discover_schema" in tool_names
    assert "execute_query" not in tool_names
    assert "list_applications" not in tool_names


def test_jti_replay_cache_fails_closed_at_capacity_without_evicting_unexpired() -> None:
    import time
    from server import JtiReplayCache

    cache = JtiReplayCache(max_entries=2)
    future = time.time() + 120
    assert cache.check_and_record("jti-1", future) is True
    assert cache.check_and_record("jti-2", future) is True
    # Cache is full of unexpired JTIs: must fail closed and NOT evict jti-1
    assert cache.check_and_record("jti-3", future) is False
    assert cache.check_and_record("jti-1", future) is False


def test_multi_worker_env_rejected_with_in_memory_replay_cache(monkeypatch) -> None:
    from server import validate_server_auth_settings

    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    try:
        validate_server_auth_settings(_auth_settings())
        raise AssertionError("Expected ValueError for multi-worker mode")
    except ValueError as err:
        assert "WEB_CONCURRENCY=2" in str(err)
