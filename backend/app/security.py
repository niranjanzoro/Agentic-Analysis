from __future__ import annotations

import fnmatch
import importlib
import logging
import os
from collections import defaultdict, deque
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Protocol, cast

from pydantic import ValidationError

from app.contracts.security import AuthorizationDecision, Policy, Resource, User
from app.providers.interfaces import AuthenticationProvider, SecretProvider


class AuthenticationError(RuntimeError):
    pass


class InvalidCredential(AuthenticationError):
    pass


class AuthenticationUnavailable(AuthenticationError):
    pass


class AuthenticationNotConfigured(AuthenticationUnavailable):
    pass


class DisabledAuthenticationProvider:
    async def authenticate(
        self, credential: str, *, options: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        raise AuthenticationNotConfigured("Authentication is not configured.")


class EnvironmentSecretProvider:
    """Resolve an explicit env:NAME secret reference; replaceable with a vault adapter."""

    def resolve(self, reference: str) -> str:
        scheme, separator, name = reference.partition(":")
        if scheme != "env" or not separator or not name:
            raise ValueError("Unsupported secret reference.")
        value = os.environ.get(name)
        if value is None:
            raise ValueError("A referenced environment secret is unavailable.")
        return value


class AuditSink(Protocol):
    def record(self, event: Mapping[str, Any]) -> None: ...


class LoggingAuditSink:
    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._logger = logger or logging.getLogger(__name__)

    def record(self, event: Mapping[str, Any]) -> None:
        self._logger.info("authorization audit", extra={"audit": dict(event)})


class PolicyAuthorizationService:
    """Generic deny-by-default policy evaluation with explicit-deny precedence."""

    def __init__(
        self,
        policies: list[Policy | Mapping[str, Any]],
        *,
        audit_sink: AuditSink | None = None,
    ) -> None:
        self._policies = [
            item if isinstance(item, Policy) else Policy.model_validate(item) for item in policies
        ]
        identifiers = [item.policy_id for item in self._policies]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("Authorization policy identifiers must be unique.")
        self._audit = audit_sink or LoggingAuditSink()
        self._recent_denials: dict[tuple[str, str], deque[str]] = defaultdict(lambda: deque(maxlen=10))

    async def authorize(
        self,
        principal: Mapping[str, Any],
        action: str,
        resource: Mapping[str, Any],
    ) -> bool:
        decision = await self.evaluate(principal, action, resource)
        return decision.permitted

    async def evaluate(
        self,
        principal: Mapping[str, Any],
        action: str,
        resource: Mapping[str, Any],
    ) -> AuthorizationDecision:
        try:
            user = principal if isinstance(principal, User) else User.model_validate(principal)
            normalized_resource = _coerce_resource(resource)
        except (ValidationError, TypeError, ValueError):
            self._record(None, action, resource, "deny", [], "invalid_identity_or_resource")
            return AuthorizationDecision(permitted=False, reason="invalid_identity_or_resource")

        if user.tenant_id != normalized_resource.tenant_id:
            self._record(
                user,
                action,
                normalized_resource.model_dump(),
                "deny",
                [],
                "tenant_mismatch",
            )
            return AuthorizationDecision(permitted=False, reason="tenant_mismatch")

        matching = [
            policy
            for policy in self._policies
            if _subject_matches(policy, user)
            and _action_matches(policy, action)
            and _resource_matches(policy, normalized_resource)
        ]
        denies = [item for item in matching if item.effect == "deny"]
        allows = [item for item in matching if item.effect == "allow"]
        permitted = not denies and bool(allows)
        outcome = "allow" if permitted else "deny"
        matched_ids = [item.policy_id for item in (denies or allows)]
        row_filters = _resolve_row_filters(allows, user) if permitted else {}
        reason = None if permitted else ("explicit_deny" if denies else "no_matching_allow_policy")
        self._record(
            user, action, normalized_resource.model_dump(), outcome, matched_ids, reason
        )
        return AuthorizationDecision(
            permitted=permitted,
            row_filters=row_filters,
            matched_policy_ids=matched_ids,
            reason=reason,
        )

    def granted_mcp_actions_sync(
        self,
        principal: Mapping[str, Any],
        *,
        server_id: str,
    ) -> list[str]:
        """Synchronously return the subset of MCP actions permitted for this principal on server_id."""
        try:
            user = principal if isinstance(principal, User) else User.model_validate(principal)
        except (ValidationError, TypeError, ValueError):
            return []
        candidate_actions = (
            "data.discover_applications",
            "data.read_metadata",
            "data.execute_query",
            "analytics.read_query",
        )
        resource = Resource(
            resource_type="*",
            resource_id="*",
            tenant_id=user.tenant_id,
            server_id=server_id,
            application_id="*",
        )
        granted: list[str] = []
        for action in candidate_actions:
            matching = [
                policy
                for policy in self._policies
                if _subject_matches(policy, user)
                and _action_matches(policy, action)
                and _resource_matches(policy, resource)
            ]
            denies = [p for p in matching if p.effect == "deny"]
            allows = [p for p in matching if p.effect == "allow"]
            if not denies and allows:
                granted.append(action)
        return granted

    async def granted_mcp_actions(
        self,
        principal: Mapping[str, Any],
        *,
        server_id: str,
    ) -> list[str]:
        return self.granted_mcp_actions_sync(principal, server_id=server_id)

    def _record(
        self,
        user: User | None,
        action: str,
        resource: Mapping[str, Any],
        outcome: str,
        policy_ids: list[str],
        reason: str | None,
    ) -> None:
        resource_type = resource.get("resource_type")
        resource_id = resource.get("resource_id")
        tenant_id = user.tenant_id if user else resource.get("tenant_id")
        attrs = resource.get("attributes")
        query_fingerprint = (
            attrs.get("query_fingerprint")
            if isinstance(attrs, Mapping)
            else resource.get("query_fingerprint")
        )
        timestamp = datetime.now(UTC).isoformat()
        self._audit.record(
            {
                "event": "authorization.decision",
                "timestamp": timestamp,
                "user_id": user.user_id if user else None,
                "tenant_id": tenant_id,
                "role_ids": [role.role_id for role in user.roles] if user else [],
                "action": action,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "server_id": resource.get("server_id"),
                "application_id": resource.get("application_id"),
                "entity_ids": list(resource.get("entity_ids", [])) if isinstance(resource.get("entity_ids"), list) else [],
                "field_ids": list(resource.get("field_ids", [])) if isinstance(resource.get("field_ids"), list) else [],
                "query_fingerprint": query_fingerprint,
                "outcome": outcome,
                "policy_ids": policy_ids,
                "reason": reason,
            }
        )
        if outcome == "deny" and user is not None:
            key = (str(tenant_id or ""), user.user_id)
            self._recent_denials[key].append(timestamp)
            if reason == "tenant_mismatch" or len(self._recent_denials[key]) >= 3:
                self._audit.record(
                    {
                        "event": "security.suspicious_activity",
                        "timestamp": timestamp,
                        "user_id": user.user_id,
                        "tenant_id": tenant_id,
                        "action": action,
                        "reason": reason or "repeated_denials",
                        "recent_denial_count": len(self._recent_denials[key]),
                    }
                )


class IdentityService:
    def __init__(
        self,
        provider: AuthenticationProvider,
        options: Mapping[str, Any],
    ) -> None:
        self._provider = provider
        self._options = dict(options)

    async def authenticate(self, credential: str) -> User:
        try:
            identity = await self._provider.authenticate(credential, options=self._options)
            return User.model_validate(identity)
        except InvalidCredential:
            raise
        except AuthenticationError:
            raise
        except ValidationError as error:
            raise AuthenticationUnavailable(
                "The identity provider returned an invalid identity."
            ) from error
        except Exception as error:
            raise AuthenticationUnavailable(
                "The configured identity provider could not validate the credential."
            ) from error


def load_authentication_provider(configured: str) -> AuthenticationProvider:
    provider = _load_configured_class(configured, DisabledAuthenticationProvider)
    if not callable(getattr(provider, "authenticate", None)):
        raise TypeError("The configured identity provider must implement authenticate().")
    return cast(AuthenticationProvider, provider)


def load_secret_provider(configured: str) -> SecretProvider:
    provider = _load_configured_class(configured, None)
    if not callable(getattr(provider, "resolve", None)):
        raise TypeError("The configured secret provider must implement resolve().")
    return cast(SecretProvider, provider)


def resolve_secret_references(
    value: Any,
    provider: SecretProvider,
) -> Any:
    if isinstance(value, Mapping):
        if set(value) == {"$secret"} and isinstance(value["$secret"], str):
            return provider.resolve(value["$secret"])
        return {key: resolve_secret_references(item, provider) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_secret_references(item, provider) for item in value]
    return value


def _load_configured_class(configured: str, disabled_class: type[Any] | None) -> Any:
    name = configured.strip()
    if name.casefold() == "disabled" and disabled_class is not None:
        return disabled_class()
    module_name, separator, class_name = name.partition(":")
    if not separator or not module_name or not class_name:
        raise ValueError("Provider must be 'disabled' or a Python module:Class path.")
    try:
        provider_class = getattr(importlib.import_module(module_name), class_name)
        return provider_class()
    except (ImportError, AttributeError, TypeError) as error:
        raise ValueError("The configured security provider could not be loaded.") from error


def _subject_matches(policy: Policy, user: User) -> bool:
    selector = policy.subjects
    if selector.tenant_ids and user.tenant_id not in selector.tenant_ids:
        return False
    effective_permissions = user.effective_permissions
    return (
        selector.all_authenticated
        or user.user_id in selector.user_ids
        or bool(set(selector.role_ids).intersection(role.role_id for role in user.roles))
        or bool(set(selector.permission_ids).intersection(effective_permissions))
        or (
            bool(selector.tenant_ids)
            and not (selector.user_ids or selector.role_ids or selector.permission_ids)
        )
    )


def _action_matches(policy: Policy, action: str) -> bool:
    return any(fnmatch.fnmatchcase(action, pattern) for pattern in policy.actions)


def _pattern_list_matches(
    patterns: list[str], values: list[str], *, effect: str
) -> bool:
    if not patterns:
        return True
    if effect == "deny":
        return any(
            fnmatch.fnmatchcase(val, pat) for val in values for pat in patterns
        )
    if not values:
        return True
    return all(
        any(fnmatch.fnmatchcase(val, pat) for pat in patterns) for val in values
    )


def _resource_matches(policy: Policy, resource: Resource) -> bool:
    selector = policy.resource
    for key in ("resource_type", "resource_id", "tenant_id", "server_id", "application_id", "database_id", "schema_id"):
        expected = getattr(selector, key)
        actual = getattr(resource, key)
        if expected != "*" and expected != (actual or ""):
            return False
    if not _pattern_list_matches(selector.entity_ids, resource.entity_ids, effect=policy.effect):
        return False
    if not _pattern_list_matches(selector.field_ids, resource.field_ids, effect=policy.effect):
        return False
    if selector.relationship_ids:
        if policy.effect == "deny":
            if not any(rel in resource.relationship_ids for rel in selector.relationship_ids):
                return False
        elif resource.relationship_ids and not all(
            rel in selector.relationship_ids for rel in resource.relationship_ids
        ):
            return False
    return all(
        selector_value == "*" or resource.attributes.get(key) == selector_value
        for key, selector_value in selector.attributes.items()
    )


def _resolve_row_filters(policies: list[Policy], user: User) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for policy in policies:
        for entity, filters in policy.resource.row_filters.items():
            target = merged.setdefault(entity, {})
            for col, raw_val in filters.items():
                target[col] = _resolve_user_placeholder(raw_val, user)
    return merged


def _resolve_user_placeholder(value: Any, user: User) -> Any:
    if not isinstance(value, str):
        return value
    if value == "$user.tenant_id":
        return user.tenant_id
    if value == "$user.user_id":
        return user.user_id
    if value.startswith("$user.attributes."):
        attr_key = value.removeprefix("$user.attributes.")
        return user.attributes.get(attr_key, "")
    return value


def _coerce_resource(value: Mapping[str, Any]) -> Resource:
    if "resource_type" in value or "resource_id" in value:
        return Resource.model_validate(value)
    application_id = value.get("application_id")
    server_id = value.get("server_id")
    operation = value.get("operation")
    resource_type = (
        "query"
        if operation is not None
        else ("application" if application_id is not None else "server")
    )
    resource_id = application_id or server_id
    if resource_id is None:
        raise ValueError("A policy resource requires an identifier.")
    core_keys = {
        "application_id",
        "server_id",
        "operation",
        "tenant_id",
        "database_id",
        "schema_id",
        "entity_ids",
        "field_ids",
        "relationship_ids",
    }
    attributes = {
        str(key): str(item)
        for key, item in value.items()
        if key not in core_keys and item is not None and isinstance(item, (str, int, float, bool))
    }
    if operation is not None:
        attributes["operation"] = str(operation)
    raw_entities = value.get("entity_ids", [])
    raw_fields = value.get("field_ids", [])
    raw_rels = value.get("relationship_ids", [])
    return Resource(
        resource_type=resource_type,
        resource_id=str(resource_id),
        tenant_id=str(value.get("tenant_id") or "default"),
        server_id=str(server_id) if server_id is not None else None,
        application_id=str(application_id) if application_id is not None else None,
        database_id=str(value["database_id"]) if value.get("database_id") is not None else None,
        schema_id=str(value["schema_id"]) if value.get("schema_id") is not None else None,
        entity_ids=[str(item) for item in raw_entities] if isinstance(raw_entities, list) else [],
        field_ids=[str(item) for item in raw_fields] if isinstance(raw_fields, list) else [],
        relationship_ids=[dict(item) for item in raw_rels if isinstance(item, Mapping)]
        if isinstance(raw_rels, list)
        else [],
        attributes=attributes,
    )
