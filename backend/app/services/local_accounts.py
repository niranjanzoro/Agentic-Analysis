from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from collections.abc import Mapping
from typing import Any

import jwt

from app.contracts.security import Permission, Role, User

_SESSION_ISSUER = "analytics-local-auth"
_SESSION_AUDIENCE = "analytics-api"
_SERVER_BOOT_ID = secrets.token_hex(16)


def get_server_boot_id() -> str:
    return _SERVER_BOOT_ID


def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    actual_salt = salt if salt is not None else os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), actual_salt, 100_000)
    return actual_salt.hex(), digest.hex()


def verify_password(password: str, salt_hex: str, hash_hex: str) -> bool:
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    _, computed = hash_password(password, salt)
    return hmac.compare_digest(computed, hash_hex)


def mint_session_token(
    user: User,
    *,
    secret: str,
    ttl_seconds: int = 86400,
    boot_id: str | None = None,
) -> str:
    now = int(time.time())
    payload: dict[str, Any] = {
        "iss": _SESSION_ISSUER,
        "aud": _SESSION_AUDIENCE,
        "sub": user.user_id,
        "tenant_id": user.tenant_id,
        "roles": [r.model_dump(mode="json") for r in user.roles],
        "permissions": [p.model_dump(mode="json") for p in user.permissions],
        "attributes": dict(user.attributes),
        "iat": now,
        "exp": now + ttl_seconds,
    }
    if boot_id:
        payload["boot_id"] = boot_id
    return jwt.encode(payload, secret, algorithm="HS256")


def verify_session_token(
    token: str,
    *,
    secret: str,
    expected_boot_id: str | None = None,
) -> User | None:
    if not secret:
        return None
    try:
        unverified = jwt.decode(token, options={"verify_signature": False})
    except Exception:
        return None
    if not isinstance(unverified, Mapping) or unverified.get("iss") != _SESSION_ISSUER:
        return None
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer=_SESSION_ISSUER,
            audience=_SESSION_AUDIENCE,
        )
    except jwt.InvalidTokenError:
        return None
    if expected_boot_id and claims.get("boot_id") != expected_boot_id:
        return None
    roles = [Role.model_validate(r) for r in claims.get("roles", []) if isinstance(r, Mapping)]
    permissions = [
        Permission.model_validate(p)
        for p in claims.get("permissions", [])
        if isinstance(p, Mapping)
    ]
    attrs = claims.get("attributes")
    return User(
        user_id=str(claims["sub"]),
        tenant_id=str(claims.get("tenant_id") or "default"),
        roles=roles,
        permissions=permissions,
        attributes={str(k): str(v) for k, v in attrs.items()} if isinstance(attrs, Mapping) else {},
    )
