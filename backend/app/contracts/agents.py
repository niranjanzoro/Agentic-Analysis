from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.dashboard import DashboardSpec
from app.contracts.visualization import AnalyticsResult


class SemanticFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attribute: str = Field(min_length=1)
    operator: str = Field(min_length=1)
    value: Any


class SemanticSort(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attribute: str = Field(min_length=1)
    direction: Literal["asc", "desc"] = "desc"


class SemanticIntent(BaseModel):
    """A source-neutral description of an analytical request."""

    model_config = ConfigDict(extra="forbid")

    metric: str | None = None
    dimensions: list[str] = Field(default_factory=list)
    filters: list[SemanticFilter] = Field(default_factory=list)
    time_range: str | None = None
    aggregation: str | None = None
    sort: list[SemanticSort] = Field(default_factory=list)
    question: str = Field(min_length=1)
    clarification_needed: bool = False
    clarification_question: str | None = None


class ConversationTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_message: str = Field(min_length=1)
    intent: SemanticIntent | None = None
    schema_context: dict[str, Any] | None = None


class ConversationState(BaseModel):
    """Structured conversation memory with no source-specific assumptions."""

    model_config = ConfigDict(extra="forbid")

    state_version: int = Field(default=1, ge=1)
    conversation_id: str = Field(min_length=1)
    owner_id: str | None = None
    tenant_id: str | None = None
    selected_server_id: str | None = None
    selected_application_id: str | None = None
    query_state: "ConversationQueryState" = Field(default_factory=lambda: ConversationQueryState())
    turns: list[ConversationTurn] = Field(default_factory=list)
    pending_clarification: str | None = None


class ConversationQueryState(BaseModel):
    """Source-neutral active analysis and its latest reusable artifacts."""

    model_config = ConfigDict(extra="forbid")

    application: str | None = None
    data_source: str | None = None
    metrics: list[str] = Field(default_factory=list)
    dimensions: list[str] = Field(default_factory=list)
    filters: list[SemanticFilter] = Field(default_factory=list)
    time_range: str | None = None
    sort: list[dict[str, Any]] = Field(default_factory=list)
    limit: int | None = Field(default=None, ge=1)
    previous_query: SemanticIntent | None = None
    previous_result: AnalyticsResult | None = None
    dashboard_state: DashboardSpec | None = None

    def as_intent(self, question: str | None = None) -> SemanticIntent:
        previous = self.previous_query
        return SemanticIntent(
            metric=self.metrics[0] if self.metrics else None,
            dimensions=list(self.dimensions),
            filters=list(self.filters),
            time_range=self.time_range,
            aggregation=previous.aggregation if previous else None,
            sort=list(previous.sort) if previous else [],
            question=question
            or (previous.question if previous else "Continue the current analysis"),
        )


class ConversationIntentUpdate(BaseModel):
    """Model-produced semantic patch; omitted properties remain unchanged."""

    model_config = ConfigDict(extra="forbid")

    operation: Literal["new_query", "refine", "clarify"]
    metric: str | None = None
    dimensions: list[str] | None = None
    filters: list[SemanticFilter] | None = None
    time_range: str | None = None
    aggregation: str | None = None
    sort: list[SemanticSort] | None = None
    limit: int | None = Field(default=None, ge=1)
    question: str = Field(min_length=1)
    clarification_question: str | None = None


class RelevantEntity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_id: str
    reason: str = ""
    relevant_field_ids: list[str] = Field(default_factory=list)


class GenericSchemaContext(BaseModel):
    """Discovered metadata and relevance references, retaining provider IDs."""

    model_config = ConfigDict(extra="forbid")

    server_id: str
    application_id: str
    query_dialect: str | None = None
    capabilities: list[dict[str, Any]]
    entities: list[dict[str, Any]]
    fields: list[dict[str, Any]]
    relationships: list[dict[str, Any]]
    relevant_relationships: list[dict[str, Any]]
    relevant_entities: list[RelevantEntity]


class SchemaRelevanceSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    relevant_entities: list[RelevantEntity] = Field(default_factory=list)
    relevant_relationships: list[dict[str, Any]] = Field(default_factory=list)


class AgentError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Literal["invalid_model_output", "missing_capability", "invalid_metadata"]
    message: str
