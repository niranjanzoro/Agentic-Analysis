from __future__ import annotations

import asyncio
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWK

from app.providers.oidc_auth import OIDCAuthenticationProvider
from app.security import AuthenticationUnavailable, InvalidCredential, load_authentication_provider


def _rsa_jwk(kid: str):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_dict = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk_dict["kid"] = kid
    jwk_dict["use"] = "sig"
    jwk_dict["alg"] = "RS256"
    return private_key, jwk_dict


def test_oidc_provider_loads_via_generic_loader_and_parses_standard_jwks_keys() -> None:
    provider = load_authentication_provider("app.providers.oidc_auth:OIDCAuthenticationProvider")
    assert isinstance(provider, OIDCAuthenticationProvider)

    priv, jwk_dict = _rsa_jwk("kid-1")
    provider._jwks_cache = {"keys": [jwk_dict]}
    provider._jwks_cache_time = time.time()

    now = int(time.time())
    token = jwt.encode(
        {
            "sub": "user-99",
            "iss": "https://idp.example.com",
            "aud": "analytics-api",
            "exp": now + 300,
            "nbf": now - 5,
            "iat": now,
            "tenant_id": "tenant-omega",
            "roles": ["reader", {"role_id": "analyst", "permissions": ["analytics.read"]}],
            "realm_access": {"roles": ["realm-viewer"]},
        },
        priv,
        algorithm="RS256",
        headers={"kid": "kid-1"},
    )
    user = asyncio.run(
        provider.authenticate(
            token,
            options={
                "issuer_url": "https://idp.example.com",
                "audience": "analytics-api",
                "require_tenant_claim": True,
            },
        )
    )
    assert user["user_id"] == "user-99"
    assert user["tenant_id"] == "tenant-omega"
    assert {r["role_id"] for r in user["roles"]} == {"reader", "analyst", "realm-viewer"}


def test_oidc_rejects_unknown_kid_unsupported_alg_nbf_and_bad_signature() -> None:
    priv1, jwk1 = _rsa_jwk("kid-1")
    priv2, _jwk2 = _rsa_jwk("kid-2")
    provider = OIDCAuthenticationProvider(
        issuer_url="https://idp.example.com",
        audience="analytics-api",
        jwks_url="https://idp.example.com/certs",
        jwks_refresh_cooldown_seconds=300.0,
    )
    provider._jwks_cache = {"keys": [jwk1]}
    provider._jwks_cache_time = time.time()
    provider._last_refresh_attempt = time.time()  # prevent network call on unknown kid

    now = int(time.time())
    # Unknown kid
    t_unknown = jwt.encode(
        {"sub": "u", "iss": "https://idp.example.com", "aud": "analytics-api", "exp": now + 60},
        priv2,
        algorithm="RS256",
        headers={"kid": "kid-2"},
    )
    with pytest.raises(InvalidCredential, match="kid"):
        asyncio.run(provider.authenticate(t_unknown, options={}))

    # Bad signature
    t_badsig = jwt.encode(
        {"sub": "u", "iss": "https://idp.example.com", "aud": "analytics-api", "exp": now + 60},
        priv2,
        algorithm="RS256",
        headers={"kid": "kid-1"},
    )
    with pytest.raises(InvalidCredential):
        asyncio.run(provider.authenticate(t_badsig, options={}))

    # Future nbf
    t_nbf = jwt.encode(
        {
            "sub": "u",
            "iss": "https://idp.example.com",
            "aud": "analytics-api",
            "exp": now + 600,
            "nbf": now + 300,
        },
        priv1,
        algorithm="RS256",
        headers={"kid": "kid-1"},
    )
    with pytest.raises(InvalidCredential, match="nbf"):
        asyncio.run(provider.authenticate(t_nbf, options={}))

    # Unsupported alg (HS256 confusion)
    t_hs = jwt.encode(
        {"sub": "u", "iss": "https://idp.example.com", "aud": "analytics-api", "exp": now + 60},
        "secret-key",
        algorithm="HS256",
        headers={"kid": "kid-1"},
    )
    with pytest.raises(InvalidCredential, match="algorithm"):
        asyncio.run(provider.authenticate(t_hs, options={}))


def test_oidc_rejects_missing_required_tenant_claim() -> None:
    priv, jwk1 = _rsa_jwk("kid-1")
    provider = OIDCAuthenticationProvider(
        issuer_url="https://idp.example.com",
        audience="analytics-api",
        require_tenant_claim=True,
    )
    provider._jwks_cache = {"keys": [jwk1]}
    provider._jwks_cache_time = time.time()
    now = int(time.time())
    token = jwt.encode(
        {"sub": "u", "iss": "https://idp.example.com", "aud": "analytics-api", "exp": now + 60},
        priv,
        algorithm="RS256",
        headers={"kid": "kid-1"},
    )
    with pytest.raises(InvalidCredential, match="tenant"):
        asyncio.run(provider.authenticate(token, options={}))
