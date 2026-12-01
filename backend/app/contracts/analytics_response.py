from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.agents import ConversationState, SemanticIntent
from app.contracts.dashboard import DashboardSpec
from app.contracts.root_cause import RootCauseAnalysis
from app.contracts.visualization import AnalyticsResult


class AnalyticsInsight(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["result_summary", "metric_change"]
    text: str
    evidence_fields: list[str] = Field(default_factory=list)


class StructuredInterpretation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    summary: str
    key_metrics: list[dict[str, Any]] = Field(default_factory=list)
    observations: list[str] = Field(default_factory=list)
    comparisons: list[str] = Field(default_factory=list)
    trends: list[str] = Field(default_factory=list)
    anomalies: list[str] = Field(default_factory=list)
    charts: list[dict[str, Any]] = Field(default_factory=list)
    tables: list[dict[str, Any]] = Field(default_factory=list)
    data_limitations: list[str] = Field(default_factory=list)
    evidence_references: list[str] = Field(default_factory=list)


class AnalyticsRequestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["completed", "clarification_required"]
    summary: str
    conversation_id: str
    application: dict[str, str]
    query: SemanticIntent | None = None
    conversation: ConversationState
    analysis: AnalyticsResult | None = None
    results: dict[str, AnalyticsResult] = Field(default_factory=dict)
    dashboard: DashboardSpec | None = None
    insights: list[AnalyticsInsight] = Field(default_factory=list)
    interpretation: StructuredInterpretation | None = None
    recommendation: str | None = None
    root_cause: RootCauseAnalysis | None = None
