from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from typing import Any

import httpx
import jwt
from jwt import PyJWK

from app.providers.interfaces import AuthenticationProvider
from app.security import AuthenticationUnavailable, InvalidCredential


class OIDCAuthenticationProvider(AuthenticationProvider):
    """OIDC/OAuth2 authentication provider using JWT validation against JWKS."""

    def __init__(
        self,
        *,
        issuer_url: str = "",
        client_id: str = "",
        audience: str | None = None,
        jwks_url: str | None = None,
        allowed_issuers: list[str] | None = None,
        required_claims: dict[str, Any] | None = None,
        timeout_seconds: float = 10.0,
        allowed_algorithms: list[str] | None = None,
        clock_skew_seconds: int = 30,
        jwks_cache_ttl_seconds: float = 3600.0,
        jwks_refresh_cooldown_seconds: float = 30.0,
        tenant_claim: str = "tenant_id",
        require_tenant_claim: bool = False,
    ) -> None:
        self._issuer_url = issuer_url.rstrip("/")
        self._client_id = client_id
        self._audience = audience
        self._jwks_url = jwks_url or (
            f"{self._issuer_url}/protocol/openid-connect/certs" if self._issuer_url else ""
        )
        self._allowed_issuers = (
            [item.rstrip("/") for item in allowed_issuers]
            if allowed_issuers
            else ([self._issuer_url] if self._issuer_url else [])
        )
        self._required_claims = required_claims or {}
        self._timeout_seconds = timeout_seconds
        self._allowed_algorithms = allowed_algorithms or ["RS256", "ES256"]
        self._clock_skew_seconds = clock_skew_seconds
        self._jwks_cache_ttl_seconds = jwks_cache_ttl_seconds
        self._jwks_refresh_cooldown_seconds = jwks_refresh_cooldown_seconds
        self._tenant_claim = tenant_claim
        self._require_tenant_claim = require_tenant_claim
        self._jwks_cache: dict[str, Any] | None = None
        self._jwks_cache_time: float = 0.0
        self._last_refresh_attempt: float = 0.0

    def _effective_config(self, options: Mapping[str, Any]) -> dict[str, Any]:
        issuer_url = str(options.get("issuer_url") or self._issuer_url).rstrip("/")
        client_id = str(options.get("client_id") or self._client_id)
        audience_raw = options.get("audience", self._audience)
        audience = str(audience_raw) if audience_raw else None
        jwks_url = str(
            options.get("jwks_url")
            or self._jwks_url
            or (f"{issuer_url}/protocol/openid-connect/certs" if issuer_url else "")
        )
        raw_issuers = options.get("allowed_issuers")
        if isinstance(raw_issuers, list) and raw_issuers:
            allowed_issuers = [str(item).rstrip("/") for item in raw_issuers]
        elif self._allowed_issuers:
            allowed_issuers = self._allowed_issuers
        elif issuer_url:
            allowed_issuers = [issuer_url]
        else:
            allowed_issuers = []
        raw_req = options.get("required_claims", self._required_claims)
        required_claims = dict(raw_req) if isinstance(raw_req, Mapping) else {}
        raw_algs = options.get("allowed_algorithms", self._allowed_algorithms)
        allowed_algorithms = (
            [str(a) for a in raw_algs] if isinstance(raw_algs, list) and raw_algs else ["RS256", "ES256"]
        )
        return {
            "issuer_url": issuer_url,
            "client_id": client_id,
            "audience": audience,
            "jwks_url": jwks_url,
            "allowed_issuers": allowed_issuers,
            "required_claims": required_claims,
            "timeout_seconds": float(options.get("timeout_seconds", self._timeout_seconds)),
            "allowed_algorithms": allowed_algorithms,
            "clock_skew_seconds": int(options.get("clock_skew_seconds", self._clock_skew_seconds)),
            "tenant_claim": str(options.get("tenant_claim", self._tenant_claim)),
            "require_tenant_claim": bool(
                options.get("require_tenant_claim", self._require_tenant_claim)
            ),
            "role_mappings": options.get("role_mappings", {}),
            "tenant_mappings": options.get("tenant_mappings", {}),
            "allowed_roles": options.get("allowed_roles"),
        }

    async def _fetch_jwks(
        self, jwks_url: str, timeout_seconds: float, *, force_refresh: bool = False
    ) -> dict[str, Any]:
        now = time.time()
        if (
            not force_refresh
            and self._jwks_cache is not None
            and (now - self._jwks_cache_time) < self._jwks_cache_ttl_seconds
        ):
            return self._jwks_cache
        if force_refresh and (now - self._last_refresh_attempt) < self._jwks_refresh_cooldown_seconds:
            if self._jwks_cache is not None:
                return self._jwks_cache
        if not jwks_url:
            raise AuthenticationUnavailable("OIDC JWKS URL is not configured.")
        self._last_refresh_attempt = now
        try:
            async with asyncio.timeout(timeout_seconds):
                async with httpx.AsyncClient() as client:
                    response = await client.get(jwks_url)
                    response.raise_for_status()
                    jwks = response.json()
        except Exception as error:
            raise AuthenticationUnavailable(
                f"Could not fetch JWKS from {jwks_url}: {error}"
            ) from error
        if not isinstance(jwks, dict) or (
            not isinstance(jwks.get("keys"), list) and not isinstance(jwks.get("items"), dict)
        ):
            raise AuthenticationUnavailable("JWKS endpoint returned a malformed payload.")
        self._jwks_cache = jwks
        self._jwks_cache_time = time.time()
        return jwks

    def _select_signing_key(self, jwks: Mapping[str, Any], kid: str | None) -> Any | None:
        if not kid:
            return None
        if isinstance(jwks.get("keys"), list):
            for entry in jwks["keys"]:
                if isinstance(entry, Mapping) and entry.get("kid") == kid:
                    try:
                        return PyJWK.from_dict(dict(entry)).key
                    except Exception as error:
                        raise AuthenticationUnavailable("Malformed JWK entry in JWKS.") from error
            return None
        items = jwks.get("items")
        if isinstance(items, Mapping):
            return items.get(kid)
        return jwks.get(kid)

    async def authenticate(
        self, credential: str, *, options: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        token = credential.strip()
        if not token:
            raise InvalidCredential("Empty credential provided.")

        cfg = self._effective_config(options)
        if not cfg["allowed_issuers"] or not cfg["audience"]:
            raise AuthenticationUnavailable("OIDC issuer and audience must be configured.")

        try:
            unverified_header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError as error:
            raise InvalidCredential(f"Invalid JWT header: {error}") from error
        except Exception as error:
            raise InvalidCredential(f"Could not parse JWT: {error}") from error

        alg = unverified_header.get("alg")
        if not isinstance(alg, str) or alg not in cfg["allowed_algorithms"]:
            raise InvalidCredential("JWT uses an unsupported signing algorithm.")

        kid = unverified_header.get("kid")
        if not isinstance(kid, str) or not kid.strip():
            raise InvalidCredential("JWT header missing signing key identifier (kid).")

        try:
            unverified_claims = jwt.decode(
                token,
                options={"verify_signature": False},
                algorithms=cfg["allowed_algorithms"],
            )
        except Exception as error:
            raise InvalidCredential(f"Could not decode JWT: {error}") from error

        issuer = unverified_claims.get("iss")
        if not isinstance(issuer, str) or issuer.rstrip("/") not in cfg["allowed_issuers"]:
            raise InvalidCredential("Invalid JWT issuer.")

        jwks = await self._fetch_jwks(cfg["jwks_url"], cfg["timeout_seconds"])
        signing_key = self._select_signing_key(jwks, kid)
        if signing_key is None:
            jwks = await self._fetch_jwks(
                cfg["jwks_url"], cfg["timeout_seconds"], force_refresh=True
            )
            signing_key = self._select_signing_key(jwks, kid)
        if signing_key is None:
            raise InvalidCredential("Unknown signing key identifier (kid).")

        try:
            decoded = jwt.decode(
                token,
                key=signing_key,
                algorithms=cfg["allowed_algorithms"],
                audience=cfg["audience"],
                issuer=cfg["issuer_url"] or issuer,
                leeway=cfg["clock_skew_seconds"],
                options={"require": ["exp", "sub"]},
            )
        except jwt.ExpiredSignatureError as error:
            raise InvalidCredential("JWT has expired.") from error
        except jwt.ImmatureSignatureError as error:
            raise InvalidCredential("JWT is not yet valid (nbf).") from error
        except jwt.InvalidTokenError as error:
            raise InvalidCredential(f"Invalid JWT: {error}") from error
        except Exception as error:
            raise InvalidCredential(f"JWT verification failed: {error}") from error

        for claim_name, expected_val in cfg["required_claims"].items():
            if claim_name not in decoded:
                raise InvalidCredential(f"Missing required claim: {claim_name}")
            if expected_val not in (True, "true", "True") and decoded[claim_name] != expected_val:
                raise InvalidCredential(f"Invalid required claim: {claim_name}")

        user_id = str(decoded.get("sub", "")).strip()
        if not user_id:
            raise InvalidCredential("JWT missing required 'sub' claim.")

        tenant_id = _extract_tenant_id(
            decoded,
            tenant_claim=cfg["tenant_claim"],
            require_tenant_claim=cfg["require_tenant_claim"],
            tenant_mappings=cfg["tenant_mappings"],
        )
        role_objects, permission_objects = _extract_roles_and_permissions(
            decoded,
            client_id=cfg["client_id"],
            role_mappings=cfg["role_mappings"],
            allowed_roles=cfg["allowed_roles"],
        )
        raw_attrs = decoded.get("attributes")
        attributes = (
            {str(k): str(v) for k, v in raw_attrs.items()}
            if isinstance(raw_attrs, Mapping)
            else {}
        )

        return {
            "user_id": user_id,
            "tenant_id": tenant_id,
            "roles": role_objects,
            "permissions": permission_objects,
            "attributes": attributes,
        }


def _extract_tenant_id(
    decoded: Mapping[str, Any],
    *,
    tenant_claim: str,
    require_tenant_claim: bool,
    tenant_mappings: Mapping[str, Any],
) -> str:
    raw_tenant = decoded.get(tenant_claim)
    if raw_tenant is None or not isinstance(raw_tenant, str) or not raw_tenant.strip():
        if require_tenant_claim:
            raise InvalidCredential(f"JWT missing required tenant claim: {tenant_claim}")
        return "default"
    tenant_val = raw_tenant.strip()
    if isinstance(tenant_mappings, Mapping) and tenant_mappings:
        mapped = tenant_mappings.get(tenant_val)
        if not isinstance(mapped, str) or not mapped.strip():
            raise InvalidCredential("Tenant claim does not map to a configured tenant.")
        return str(mapped).strip()
    return str(tenant_val)


def _extract_roles_and_permissions(
    decoded: Mapping[str, Any],
    *,
    client_id: str,
    role_mappings: Mapping[str, Any],
    allowed_roles: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    raw_perms = decoded.get("permissions", [])
    perm_list = (
        [str(p) for p in raw_perms if p]
        if isinstance(raw_perms, list)
        else ([str(raw_perms)] if isinstance(raw_perms, str) and raw_perms else [])
    )
    permission_objects = [{"permission_id": p} for p in perm_list]

    raw_roles: list[Any] = []
    if "roles" in decoded:
        val = decoded["roles"]
        raw_roles.extend(val if isinstance(val, list) else [val])
    realm_access = decoded.get("realm_access")
    if isinstance(realm_access, Mapping) and isinstance(realm_access.get("roles"), list):
        raw_roles.extend(realm_access["roles"])
    resource_access = decoded.get("resource_access")
    if client_id and isinstance(resource_access, Mapping):
        client_access = resource_access.get(client_id)
        if isinstance(client_access, Mapping) and isinstance(client_access.get("roles"), list):
            raw_roles.extend(client_access["roles"])

    allowed_set = set(str(r) for r in allowed_roles) if isinstance(allowed_roles, list) else None
    role_objects: list[dict[str, Any]] = []
    seen_roles: set[str] = set()
    for role in raw_roles:
        if isinstance(role, str):
            role_id = role.strip()
            role_perms: list[dict[str, str]] = []
        elif isinstance(role, Mapping):
            role_id = str(role.get("role_id") or role.get("name") or "").strip()
            raw_rp = role.get("permissions", [])
            role_perms = [
                {"permission_id": str(p.get("permission_id") if isinstance(p, Mapping) else p)}
                for p in (raw_rp if isinstance(raw_rp, list) else [])
                if p
            ]
        else:
            continue
        if not role_id:
            continue
        if isinstance(role_mappings, Mapping) and role_mappings:
            mapped_role = role_mappings.get(role_id)
            if not isinstance(mapped_role, str) or not mapped_role.strip():
                continue
            role_id = mapped_role.strip()
        if allowed_set is not None and role_id not in allowed_set:
            continue
        if role_id not in seen_roles:
            seen_roles.add(role_id)
            role_objects.append({"role_id": role_id, "permissions": role_perms})
    return role_objects, permission_objects


def load_oidc_authentication_provider(
    configured: str,
    *,
    issuer_url: str | None = None,
    client_id: str | None = None,
    audience: str | None = None,
    jwks_url: str | None = None,
    allowed_issuers: list[str] | None = None,
    required_claims: dict[str, Any] | None = None,
    timeout_seconds: float | None = None,
) -> OIDCAuthenticationProvider | None:
    """Load OIDC provider from configuration string (module:Class path)."""
    from typing import cast

    name = configured.strip()
    if name.casefold() == "disabled":
        return None
    module_name, separator, class_name = name.partition(":")
    if not separator or not module_name or not class_name:
        raise ValueError("OIDC provider must be 'disabled' or a Python module:Class path.")
    try:
        provider_class = getattr(__import__(module_name, fromlist=[class_name]), class_name)
        kwargs: dict[str, Any] = {}
        if issuer_url is not None:
            kwargs["issuer_url"] = issuer_url
        if client_id is not None:
            kwargs["client_id"] = client_id
        if audience is not None:
            kwargs["audience"] = audience
        if jwks_url is not None:
            kwargs["jwks_url"] = jwks_url
        if allowed_issuers is not None:
            kwargs["allowed_issuers"] = allowed_issuers
        if required_claims is not None:
            kwargs["required_claims"] = required_claims
        if timeout_seconds is not None:
            kwargs["timeout_seconds"] = timeout_seconds
        return cast(OIDCAuthenticationProvider, provider_class(**kwargs))
    except (ImportError, AttributeError, TypeError) as error:
        raise ValueError(f"The configured OIDC provider could not be loaded: {error}") from error
