from __future__ import annotations

import asyncio

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.adapters.mcp_client import MCPAccessError, StreamableHTTPMCPClient, build_catalog, mint_user_context_token
from app.config import Settings
from app.runtime import validate_mcp_startup_config


def test_startup_validation_fails_closed_when_mcp_auth_config_missing() -> None:
    bad_settings = Settings(
        app_env="production",
        mcp_server_urls_json='{"crm": "http://demo-mcp-crm:8090/mcp"}',
        mcp_service_token="",
        mcp_context_signing_key="",
    )
    with pytest.raises(ValueError, match="MCP"):
        validate_mcp_startup_config(bad_settings)


def test_client_headers_fail_closed_when_principal_or_credentials_missing() -> None:
    client_no_principal = StreamableHTTPMCPClient(
        "http://demo-mcp-crm:8090/mcp",
        service_token="svc-tok",
        context_signing_key="a-32-byte-signing-key-for-testing!!",
        principal=None,
    )
    with pytest.raises(MCPAccessError, match="principal|context|identity"):
        client_no_principal._headers()

    client_no_service = StreamableHTTPMCPClient(
        "http://demo-mcp-crm:8090/mcp",
        service_token="",
        context_signing_key="a-32-byte-signing-key-for-testing!!",
        principal={"user_id": "u1", "tenant_id": "t1"},
    )
    with pytest.raises(MCPAccessError, match="service"):
        client_no_service._headers()


def test_mint_asymmetric_rs256_token_with_kid_and_jti() -> None:
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode()

    token = mint_user_context_token(
        {"user_id": "alice", "tenant_id": "t1", "roles": [], "permissions": ["data.read_metadata"]},
        signing_key=priv_pem,
        algorithm="RS256",
        key_id="key-2026-01",
        issuer="analytics-backend",
        audience="demo-crm",
        ttl_seconds=60,
    )
    header = jwt.get_unverified_header(token)
    assert header["alg"] == "RS256"
    assert header["kid"] == "key-2026-01"
    claims = jwt.decode(
        token,
        pub_pem,
        algorithms=["RS256"],
        audience="demo-crm",
        issuer="analytics-backend",
        options={"require": ["sub", "tenant_id", "iat", "nbf", "exp", "jti", "iss", "aud"]},
    )
    assert claims["sub"] == "alice"
    assert claims["tenant_id"] == "t1"
    assert claims["jti"]


def test_build_catalog_cache_key_includes_user_id_and_tenant_id() -> None:
    cat_a = build_catalog(
        "crm",
        {"crm": "http://crm:8090/mcp"},
        service_token="svc",
        context_signing_key="a-32-byte-signing-key-for-testing!!",
        principal={"user_id": "alice", "tenant_id": "t1"},
    )
    cat_b = build_catalog(
        "crm",
        {"crm": "http://crm:8090/mcp"},
        service_token="svc",
        context_signing_key="a-32-byte-signing-key-for-testing!!",
        principal={"user_id": "bob", "tenant_id": "t1"},
    )
    assert cat_a._cache_key != cat_b._cache_key
