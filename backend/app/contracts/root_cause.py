from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.agents import SemanticFilter


class ComparisonCohort(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    filters: list[SemanticFilter] = Field(default_factory=list)
    time_range: str | None = None


class RootCauseRequest(BaseModel):
    """User-selected metric and two comparable cohorts; all values are semantic."""

    model_config = ConfigDict(extra="forbid")

    metric: str = Field(min_length=1)
    aggregation: Literal["count", "sum", "avg", "min", "max"] = "avg"
    baseline: ComparisonCohort
    current: ComparisonCohort
    max_candidates: int = Field(default=12, ge=1, le=50)


class MetricChangeEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: str
    aggregation: str
    baseline_label: str
    baseline_value: float
    current_label: str
    current_value: float
    absolute_change: float
    relative_change: float | None = None
    direction: Literal["increase", "decrease", "unchanged"]


class CategoryEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    baseline_value: float
    current_value: float
    change: float
    baseline_count: float = Field(ge=0)
    current_count: float = Field(ge=0)
    baseline_share: float = Field(ge=0, le=1)
    current_share: float = Field(ge=0, le=1)
    composition_contribution: float
    within_group_contribution: float


class CandidateFactor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension: str
    evidence_entity: str
    evidence_field: str
    rank: int = Field(ge=1)
    evidence_score: float = Field(ge=0)
    categories: list[CategoryEvidence]
    evidence_statement: str


class RootCauseDerivedAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: str
    candidates_examined: int = Field(ge=0)
    evidence_queries: int = Field(ge=0)
    factors: list[CandidateFactor]
    candidates_without_usable_evidence: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class RootCauseAnalysis(BaseModel):
    """Observed facts, derived association evidence, interpretation and recommendation."""

    model_config = ConfigDict(extra="forbid")

    observed_data: MetricChangeEvidence
    derived_analysis: RootCauseDerivedAnalysis
    interpretation: str
    recommendation: str
    interpretation_type: Literal["association_based"] = "association_based"
    causation_established: Literal[False] = False
