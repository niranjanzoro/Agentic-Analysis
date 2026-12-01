from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class FieldReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_id: str = Field(min_length=1)
    field_id: str = Field(min_length=1)


class PlannedFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: FieldReference
    operator: str = Field(min_length=1)
    value: Any = None


class PlannedSort(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: FieldReference
    direction: Literal["asc", "desc"] = "desc"


class SemanticQueryPlan(BaseModel):
    """Physical identifiers may appear only as references discovered at runtime."""

    model_config = ConfigDict(extra="forbid")

    server_id: str = Field(min_length=1)
    application_id: str = Field(min_length=1)
    base_entity_id: str = Field(min_length=1)
    metric: FieldReference | None = None
    metric_label: str | None = None
    dimensions: list[FieldReference] = Field(default_factory=list)
    filters: list[PlannedFilter] = Field(default_factory=list)
    aggregation: Literal["count", "sum", "avg", "min", "max"] | None = None
    relationships: list[dict[str, Any]] = Field(default_factory=list)
    time_granularity: Literal["day", "week", "month", "quarter", "year"] | None = None
    sort: list[PlannedSort] = Field(default_factory=list)


class GeneratedQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    plan: SemanticQueryPlan
    dialect: str = Field(min_length=1)
    statement: str = Field(min_length=1)
    parameters: dict[str, Any]
    limit: int = Field(ge=1)


class ValidatedQuery(BaseModel):
    """Query data admitted by SQLValidationAgent for a single source scope."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    server_id: str
    application_id: str
    statement: str
    parameters: dict[str, Any]
    limit: int = Field(ge=1)
    validation_id: str = Field(min_length=1)
    dialect: str = "mysql"
