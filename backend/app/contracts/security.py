from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Permission(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    permission_id: str = Field(min_length=1)


class Role(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    role_id: str = Field(min_length=1)
    permissions: list[Permission] = Field(default_factory=list)


class User(BaseModel):
    """Normalized identity asserted by the configured authentication provider."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: str = Field(min_length=1)
    tenant_id: str = Field(default="default", min_length=1)
    roles: list[Role] = Field(default_factory=list)
    permissions: list[Permission] = Field(default_factory=list)
    attributes: dict[str, str] = Field(default_factory=dict)

    @property
    def effective_permissions(self) -> set[str]:
        return {
            permission.permission_id
            for permission in [
                *self.permissions,
                *(permission for role in self.roles for permission in role.permissions),
            ]
        }


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    action_id: str = Field(min_length=1)


class Resource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    resource_type: str = Field(min_length=1)
    resource_id: str = Field(min_length=1)
    tenant_id: str = Field(default="default", min_length=1)
    server_id: str | None = None
    application_id: str | None = None
    database_id: str | None = None
    schema_id: str | None = None
    entity_ids: list[str] = Field(default_factory=list)
    field_ids: list[str] = Field(default_factory=list)
    relationship_ids: list[dict[str, Any]] = Field(default_factory=list)
    attributes: dict[str, str] = Field(default_factory=dict)


class PolicySubjects(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    user_ids: list[str] = Field(default_factory=list)
    role_ids: list[str] = Field(default_factory=list)
    permission_ids: list[str] = Field(default_factory=list)
    tenant_ids: list[str] = Field(default_factory=list)
    all_authenticated: bool = False

    @model_validator(mode="after")
    def require_subject_selector(self) -> "PolicySubjects":
        if not (
            self.user_ids
            or self.role_ids
            or self.permission_ids
            or self.tenant_ids
            or self.all_authenticated
        ):
            raise ValueError("A policy must declare at least one subject selector.")
        return self


class PolicyResourceSelector(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    resource_type: str = "*"
    resource_id: str = "*"
    tenant_id: str = "*"
    server_id: str = "*"
    application_id: str = "*"
    database_id: str = "*"
    schema_id: str = "*"
    entity_ids: list[str] = Field(default_factory=list)
    field_ids: list[str] = Field(default_factory=list)
    relationship_ids: list[dict[str, Any]] = Field(default_factory=list)
    row_filters: dict[str, dict[str, Any]] = Field(default_factory=dict)
    attributes: dict[str, str] = Field(default_factory=dict)


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    policy_id: str = Field(min_length=1)
    effect: Literal["allow", "deny"]
    subjects: PolicySubjects
    actions: list[str] = Field(min_length=1)
    resource: PolicyResourceSelector = Field(default_factory=PolicyResourceSelector)


class AuthorizationDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    permitted: bool
    row_filters: dict[str, dict[str, Any]] = Field(default_factory=dict)
    matched_policy_ids: list[str] = Field(default_factory=list)
    reason: str | None = None
