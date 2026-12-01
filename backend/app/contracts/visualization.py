from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.query_result import QueryResult

VisualizationMark = str
VisualizationTask = str
VisualizationDataType = Literal[
    "quantitative", "temporal", "nominal", "ordinal", "unknown"
]


class VisualizationEncoding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(min_length=1)
    data_type: VisualizationDataType
    title: str | None = None


class VisualizationAlternative(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mark: str = Field(min_length=1)
    rationale: str


class VisualizationSpec(BaseModel):
    """Renderer-neutral chart intent referencing only fields in the returned result."""

    model_config = ConfigDict(extra="forbid")

    spec_version: Literal["1.0"] = "1.0"
    task: str = Field(min_length=1)
    mark: str = Field(min_length=1)
    encodings: dict[str, VisualizationEncoding] = Field(default_factory=dict)
    aggregation: str | None = None
    cardinality: dict[str, int] = Field(default_factory=dict)
    accessibility_description: str
    alternatives: list[VisualizationAlternative] = Field(default_factory=list)
    rationale: str


class AnalyticsResult(BaseModel):
    """Generic data result paired with its automatically selected presentation."""

    model_config = ConfigDict(extra="forbid")

    result: QueryResult
    visualization: VisualizationSpec
