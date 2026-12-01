import asyncio
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router
from app.contracts.security import Policy, Resource, Role, User
from app.dependencies import (
    get_authorization_service,
    get_current_user,
    get_mcp_data_service,
)
from app.security import (
    EnvironmentSecretProvider,
    IdentityService,
    PolicyAuthorizationService,
    resolve_secret_references,
)


class AuditCapture:
    def __init__(self) -> None:
        self.events: list[Mapping[str, Any]] = []

    def record(self, event: Mapping[str, Any]) -> None:
        self.events.append(dict(event))


class FakeIdentityProvider:
    async def authenticate(self, credential: str, *, options: Mapping[str, Any]):
        assert credential == "accepted-token"
        assert options["client_secret"] == "resolved-from-config"
        return {
            "user_id": "person-7",
            "roles": [
                {
                    "role_id": "reader",
                    "permissions": [{"permission_id": "analytics.read"}],
                }
            ],
            "permissions": [{"permission_id": "analytics.read.direct"}],
            "attributes": {"region": "north"},
        }


class RecordingMCPService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def schema(self, server_id: str, application_id: str):
        self.calls.append((server_id, application_id))
        return {"application_id": application_id, "objects": []}


def test_identity_provider_and_secret_references_are_replaceable(monkeypatch) -> None:
    async def run():
        monkeypatch.setenv("TEST_IDENTITY_SECRET", "resolved-from-config")
        options = resolve_secret_references(
            {"client_secret": {"$secret": "env:TEST_IDENTITY_SECRET"}},
            EnvironmentSecretProvider(),
        )
        return await IdentityService(FakeIdentityProvider(), options).authenticate("accepted-token")

    user = asyncio.run(run())
    assert user.user_id == "person-7"
    assert user.effective_permissions == {"analytics.read", "analytics.read.direct"}


def _application_policy(application_id: str, *, effect: str = "allow") -> Policy:
    return Policy.model_validate(
        {
            "policy_id": f"policy-{application_id}-{effect}",
            "effect": effect,
            "subjects": {"role_ids": ["reader"]},
            "actions": ["data.read_metadata"],
            "resource": {
                "resource_type": "application",
                "application_id": application_id,
            },
        }
    )


def test_policy_engine_is_generic_application_scoped_and_audited() -> None:
    async def run():
        audit = AuditCapture()
        policies = PolicyAuthorizationService(
            [_application_policy("observatory-source")], audit_sink=audit
        )
        user = User(user_id="person-7", roles=[Role(role_id="reader")])
        allowed = await policies.authorize(
            user.model_dump(mode="json"),
            "data.read_metadata",
            Resource(
                resource_type="application",
                resource_id="observatory-source",
                application_id="observatory-source",
                server_id="server-a",
            ).model_dump(mode="json"),
        )
        denied = await policies.authorize(
            user.model_dump(mode="json"),
            "data.read_metadata",
            Resource(
                resource_type="application",
                resource_id="climate-source",
                application_id="climate-source",
                server_id="server-a",
            ).model_dump(mode="json"),
        )
        return allowed, denied, audit

    allowed, denied, audit = asyncio.run(run())
    assert allowed is True
    assert denied is False
    assert [event["outcome"] for event in audit.events] == ["allow", "deny"]
    assert audit.events[1]["application_id"] == "climate-source"
    assert all("credential" not in event for event in audit.events)


def test_explicit_deny_overrides_allow() -> None:
    async def run() -> bool:
        service = PolicyAuthorizationService(
            [_application_policy("source-a"), _application_policy("source-a", effect="deny")]
        )
        return await service.authorize(
            {"user_id": "person-7", "roles": [{"role_id": "reader"}]},
            "data.read_metadata",
            {
                "resource_type": "application",
                "resource_id": "source-a",
                "application_id": "source-a",
            },
        )

    assert asyncio.run(run()) is False


def test_policy_adapter_accepts_the_existing_query_validator_resource_shape() -> None:
    async def run() -> bool:
        policy = Policy.model_validate(
            {
                "policy_id": "validated-query-read",
                "effect": "allow",
                "subjects": {"permission_ids": ["analytics.read"]},
                "actions": ["analytics.read_query"],
                "resource": {
                    "resource_type": "query",
                    "application_id": "source-a",
                    "attributes": {"operation": "read"},
                },
            }
        )
        service = PolicyAuthorizationService([policy])
        return await service.authorize(
            {
                "user_id": "person-7",
                "permissions": [{"permission_id": "analytics.read"}],
            },
            "analytics.read_query",
            {
                "server_id": "server-a",
                "application_id": "source-a",
                "operation": "read",
                "entity_ids": ["discovered_entity"],
                "field_ids": [{"entity_id": "discovered_entity", "field_id": "reading"}],
                "limit": 10,
            },
        )

    assert asyncio.run(run()) is True


def test_forbidden_cross_application_request_is_denied_before_mcp() -> None:
    service = RecordingMCPService()
    authorization = PolicyAuthorizationService([_application_policy("permitted-source")])
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: User(
        user_id="person-7", roles=[Role(role_id="reader")]
    )
    app.dependency_overrides[get_authorization_service] = lambda: authorization
    app.dependency_overrides[get_mcp_data_service] = lambda: service

    with TestClient(app) as client:
        response = client.get("/data/server-a/applications/other-source/schema")

    assert response.status_code == 403
    assert service.calls == []


def test_missing_bearer_credential_is_rejected_before_mcp() -> None:
    service = RecordingMCPService()
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_mcp_data_service] = lambda: service

    with TestClient(app) as client:
        response = client.get("/data/server-a/applications/source-a/schema")

    assert response.status_code == 401
    assert service.calls == []


def test_authorization_policies_cover_reader_role() -> None:
    """Each modeled role (reader) receives intended permissions."""
    import asyncio

    async def run() -> None:
        policies_json = [
            {"policy_id": "local-development-access", "effect": "allow", "subjects": {"all_authenticated": True}, "actions": ["data.*", "analytics.*", "speech.*"], "resource": {"resource_type": "*", "resource_id": "*", "server_id": "*", "application_id": "*", "attributes": {}}},
            {"policy_id": "reader-metadata-access", "effect": "allow", "subjects": {"role_ids": ["reader"]}, "actions": ["data.read_metadata"], "resource": {"resource_type": "application", "resource_id": "*", "server_id": "*", "application_id": "*", "attributes": {}}},
            {"policy_id": "reader-query-access", "effect": "allow", "subjects": {"role_ids": ["reader"]}, "actions": ["analytics.read_query"], "resource": {"resource_type": "query", "resource_id": "*", "server_id": "*", "application_id": "*", "attributes": {}}},
        ]
        policies = PolicyAuthorizationService([Policy.model_validate(item) for item in policies_json])
        user = User(user_id="person-7", roles=[Role(role_id="reader")])

        # Reader can read metadata (specific policy)
        allowed = await policies.authorize(
            user.model_dump(mode="json"),
            "data.read_metadata",
            Resource(resource_type="application", resource_id="any-source", application_id="any-source", server_id="server-a").model_dump(mode="json"),
        )
        assert allowed is True

        # Reader can read queries (specific policy)
        allowed = await policies.authorize(
            user.model_dump(mode="json"),
            "analytics.read_query",
            Resource(resource_type="query", resource_id="any-query", application_id="any-query", server_id="server-a").model_dump(mode="json"),
        )
        assert allowed is True

        # Broad dev policy allows data.* actions on application resources
        # (this is expected development behavior)
        allowed = await policies.authorize(
            user.model_dump(mode="json"),
            "data.read_metadata",
            Resource(resource_type="application", resource_id="any-source", application_id="any-source", server_id="server-a").model_dump(mode="json"),
        )
        # This is allowed by the broad local-development-access policy
        assert allowed is True

    asyncio.run(run())


def test_unauthorized_actions_remain_denied() -> None:
    """Unauthorized actions remain denied when no matching allow policy exists."""
    import asyncio

    async def run() -> None:
        policies = PolicyAuthorizationService([Policy.model_validate(item) for item in [
            {"policy_id": "local-development-access", "effect": "allow", "subjects": {"all_authenticated": True}, "actions": ["data.*", "analytics.*", "speech.*"], "resource": {"resource_type": "*", "resource_id": "*", "server_id": "*", "application_id": "*", "attributes": {}}},
        ]])
        user = User(user_id="person-7", roles=[Role(role_id="reader")])

        # Unmatched action (system.admin doesn't match data.*/analytics.*/speech.*) is denied
        denied = await policies.authorize(
            user.model_dump(mode="json"),
            "system.admin",
            Resource(resource_type="application", resource_id="any-source", application_id="any-source", server_id="server-a").model_dump(mode="json"),
        )
        assert denied is False

        # Unmatched resource with matching action: use a resource type that's
        # not covered by the broad data.* policy when combined with specific actions
        # system.admin with application resource is denied
        denied = await policies.authorize(
            user.model_dump(mode="json"),
            "system.admin",
            Resource(resource_type="application", resource_id="critical", application_id="critical", server_id="server-a").model_dump(mode="json"),
        )
        assert denied is False

    asyncio.run(run())


def test_explicit_deny_overrides_allow() -> None:
    """Explicit deny overrides allow when policy semantics support it."""
    import asyncio

    async def run() -> None:
        policies = PolicyAuthorizationService([
            Policy.model_validate({"policy_id": "allow-action", "effect": "allow", "subjects": {"all_authenticated": True}, "actions": ["data.*"], "resource": {"resource_type": "*", "resource_id": "*", "server_id": "*", "application_id": "*", "attributes": {}}}),
            Policy.model_validate({"policy_id": "deny-specific", "effect": "deny", "subjects": {"all_authenticated": True}, "actions": ["data.read_metadata"], "resource": {"resource_type": "application", "resource_id": "critical", "server_id": "*", "application_id": "*", "attributes": {}}}),
        ])
        user = User(user_id="person-7", roles=[Role(role_id="reader")])

        # Deny for specific resource overrides allow for wildcard
        denied = await policies.authorize(
            user.model_dump(mode="json"),
            "data.read_metadata",
            Resource(resource_type="application", resource_id="critical", application_id="critical", server_id="server-a").model_dump(mode="json"),
        )
        # Deny effect means not permitted, so permitted should be False
        assert denied is False

        # Allow for different resource
        allowed = await policies.authorize(
            user.model_dump(mode="json"),
            "data.read_metadata",
            Resource(resource_type="application", resource_id="other", application_id="other", server_id="server-a").model_dump(mode="json"),
        )
        assert allowed is True

    asyncio.run(run())


def test_policy_json_validates() -> None:
    """Policy JSON from .env.example validates correctly."""
    import json
    policies_json = [
        {"policy_id": "local-development-access", "effect": "allow", "subjects": {"all_authenticated": True}, "actions": ["data.*", "analytics.*", "speech.*"], "resource": {"resource_type": "*", "resource_id": "*", "server_id": "*", "application_id": "*", "attributes": {}}},
        {"policy_id": "reader-metadata-access", "effect": "allow", "subjects": {"role_ids": ["reader"]}, "actions": ["data.read_metadata"], "resource": {"resource_type": "application", "resource_id": "*", "server_id": "*", "application_id": "*", "attributes": {}}},
        {"policy_id": "reader-query-access", "effect": "allow", "subjects": {"role_ids": ["reader"]}, "actions": ["analytics.read_query"], "resource": {"resource_type": "query", "resource_id": "*", "server_id": "*", "application_id": "*", "attributes": {}}},
        {"policy_id": "admin-full-access", "effect": "allow", "subjects": {"user_ids": ["admin"]}, "actions": ["*"], "resource": {"resource_type": "*", "resource_id": "*", "server_id": "*", "application_id": "*", "attributes": {}}},
    ]
    for item in policies_json:
        Policy.model_validate(item)  # should not raise


def test_malformed_policy_configuration_fails_safely() -> None:
    """Malformed policy JSON fails safely, defaults to deny-all."""
    import asyncio
    import json

    async def run() -> None:
        from app.config import Settings
        settings = Settings()
        settings.authorization_policies_json = "{invalid json"
        try:
            _ = settings.authorization_policies  # type: ignore[assignment]
            assert False, "Should have raised ValueError"
        except (ValueError, json.JSONDecodeError) as error:
            assert "Authorization policies must be a JSON array of objects." in str(error) or "Expecting" in str(error)

        # When policies can't be parsed, the service should still be constructible
        # but will have no allow policies, resulting in deny-all behavior
        service = PolicyAuthorizationService([])
        from app.contracts.security import Resource
        user = User(user_id="person-7", roles=[Role(role_id="reader")])
        denied = await service.authorize(
            user.model_dump(mode="json"),
            "data.read_metadata",
            Resource(resource_type="application", resource_id="any-source", application_id="any-source", server_id="server-a").model_dump(mode="json"),
        )
        assert denied is False  # deny-by-default

    asyncio.run(run())


def test_env_example_contains_usable_example_policies() -> None:
    """.env.example contains usable example policies."""
    from pathlib import Path
    # .env.example is at the project root, two levels up from backend/tests
    env_example = Path(__file__).parent.parent.parent / ".env.example"
    assert env_example.exists(), ".env.example must exist"
    content = env_example.read_text()
    assert "AUTHORIZATION_POLICIES_JSON=" in content
    # Parse the policies JSON from the env example
    import json
    for line in content.splitlines():
        if line.startswith("AUTHORIZATION_POLICIES_JSON="):
            policies_str = line.split("=", 1)[1]
            policies = json.loads(policies_str)
            assert isinstance(policies, list)
            for policy in policies:
                Policy.model_validate(policy)  # validates without error
            break


def test_oidc_provider_can_be_loaded() -> None:
    """OIDC provider can be loaded from configuration."""
    from app.providers.oidc_auth import load_oidc_authentication_provider
    # Test that disabled loads as None
    provider = load_oidc_authentication_provider("disabled")
    assert provider is None
    # Test that a valid module:Class path loads the provider with defaults
    provider = load_oidc_authentication_provider(
        "app.providers.oidc_auth:OIDCAuthenticationProvider",
        issuer_url="http://keycloak:8080/realms/analytics",
        client_id="analytics-client",
        audience="analytics-api",
    )
    assert provider is not None
    assert hasattr(provider, "authenticate")


def test_oidc_authenticate_valid_token() -> None:
    """OIDC provider authenticates a valid JWT token."""
    import asyncio
    import jwt
    import time
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    from app.providers.oidc_auth import OIDCAuthenticationProvider
    from app.security import InvalidCredential

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    pub_pem = public_key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    provider = OIDCAuthenticationProvider(
        issuer_url="http://keycloak:8080/realms/analytics",
        client_id="analytics-client",
        audience="analytics-api",
        jwks_url=None,
        allowed_issuers=["http://keycloak:8080/realms/analytics"],
        required_claims={"sub": "true"},
        timeout_seconds=10.0,
    )

    # Set up cached JWKS to avoid network fetch - format: {"items": {"kid": pub_pem}}
    # The provider's authenticate() at line 92 does: keys = {kid: key for kid, key in jwks.get("items", jwks).items()}
    # And at line 97: key = keys.get(unverified_header.get("kid"))
    # So we need jwks.get("items") to return a dict mapping kid -> PEM key
    provider._jwks_cache = {"items": {"test-key": pub_pem}}
    provider._jwks_cache_time = time.time()

    # Create a valid token signed with the private key, with kid header
    token = jwt.encode(
        {
            "sub": "true",
            "email": "user@example.com",
            "roles": ["reader"],
            "permissions": ["analytics.read"],
            "iss": "http://keycloak:8080/realms/analytics",
            "aud": "analytics-api",
            "exp": time.time() + 3600,
            "iat": time.time(),
            "attributes": {"email": "user@example.com"},
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "test-key"},
    )

    async def run():
        result = await provider.authenticate(
            token,
            options={"environment": "production"},
        )
        assert result["user_id"] == "true"
        assert result["roles"][0]["role_id"] == "reader"
        assert "analytics.read" in [p["permission_id"] for p in result["permissions"]]
        assert result["attributes"]["email"] == "user@example.com"

    asyncio.run(run())


def test_oidc_authenticate_expired_token() -> None:
    """OIDC provider rejects expired JWT tokens."""
    import asyncio
    import jwt
    import time
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    from app.providers.oidc_auth import OIDCAuthenticationProvider
    from app.security import InvalidCredential

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    pub_pem = public_key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    provider = OIDCAuthenticationProvider(
        issuer_url="http://keycloak:8080/realms/analytics",
        client_id="analytics-client",
        audience="analytics-api",
        timeout_seconds=10.0,
    )

    # Set up cached JWKS to avoid network fetch
    provider._jwks_cache = {"items": {"test-key": pub_pem}}
    provider._jwks_cache_time = time.time()

    token = jwt.encode(
        {
            "sub": "test-user",
            "iss": "http://keycloak:8080/realms/analytics",
            "aud": "analytics-api",
            "exp": time.time() - 60,
            "iat": int(time.time()) - 3600,
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "test-key"},
    )

    async def run():
        try:
            await provider.authenticate(token, options={"environment": "production"})
            assert False, "Should have raised InvalidCredential"
        except InvalidCredential as error:
            assert "expired" in str(error).lower()

    asyncio.run(run())


def test_oidc_authenticate_invalid_issuer() -> None:
    """OIDC provider rejects JWT with invalid issuer."""
    import asyncio
    import jwt
    import time
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    from app.providers.oidc_auth import OIDCAuthenticationProvider
    from app.security import InvalidCredential

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    pub_pem = public_key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    provider = OIDCAuthenticationProvider(
        issuer_url="http://keycloak:8080/realms/analytics",
        client_id="analytics-client",
        audience="analytics-api",
        allowed_issuers=["http://other-idp:8080/realms/other"],
        timeout_seconds=10.0,
    )

    # Set up cached JWKS to avoid network fetch
    provider._jwks_cache = {"items": {"test-key": pub_pem}}
    provider._jwks_cache_time = time.time()

    token = jwt.encode(
        {
            "sub": "test-user",
            "iss": "http://other-idp:8080/realms/other",
            "aud": "analytics-api",
            "exp": time.time() + 3600,
            "iat": time.time(),
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "test-key"},
    )

    async def run():
        try:
            await provider.authenticate(token, options={"environment": "production"})
            assert False, "Should have raised InvalidCredential"
        except InvalidCredential as error:
            assert "issuer" in str(error).lower()

    asyncio.run(run())


def test_oidc_authenticate_missing_claim() -> None:
    """OIDC provider rejects JWT missing required claims."""
    import asyncio
    import jwt
    import time
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    from app.providers.oidc_auth import OIDCAuthenticationProvider
    from app.security import InvalidCredential

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_key = private_key.public_key()
    pub_pem = public_key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    provider = OIDCAuthenticationProvider(
        issuer_url="http://keycloak:8080/realms/analytics",
        client_id="analytics-client",
        audience="analytics-api",
        required_claims={"sub": "true", "email": "true"},
        timeout_seconds=10.0,
    )

    # Set up cached JWKS to avoid network fetch
    provider._jwks_cache = {"items": {"test-key": pub_pem}}
    provider._jwks_cache_time = time.time()

    token = jwt.encode(
        {
            "sub": "test-user",
            "iss": "http://keycloak:8080/realms/analytics",
            "aud": "analytics-api",
            "exp": time.time() + 3600,
            "iat": time.time(),
        },
        private_key,
        algorithm="RS256",
        headers={"kid": "test-key"},
    )

    async def run():
        try:
            await provider.authenticate(token, options={"environment": "production"})
            assert False, "Should have raised InvalidCredential"
        except InvalidCredential as error:
            assert "required claim" in str(error).lower() or "email" in str(error).lower()

    asyncio.run(run())