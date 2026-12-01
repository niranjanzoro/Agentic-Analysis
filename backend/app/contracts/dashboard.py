from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.contracts.visualization import AnalyticsResult, VisualizationSpec


class SemanticDisplayMetadata(BaseModel):
    """Small, presentation-safe semantic hints for a dashboard widget."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    units: dict[str, str] = Field(default_factory=dict)


class DashboardSource(BaseModel):
    """An analysis artifact and its optional source-neutral semantic metadata."""

    model_config = ConfigDict(extra="forbid")

    artifact_id: str = Field(min_length=1, max_length=200)
    analysis: AnalyticsResult
    semantic_metadata: SemanticDisplayMetadata = Field(
        default_factory=SemanticDisplayMetadata
    )


class DashboardPosition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row: int = Field(ge=0)
    column: int = Field(ge=0)
    column_span: int = Field(ge=1)


class DashboardWidget(BaseModel):
    """Trusted generic widget; data and encodings refer to result fields."""

    model_config = ConfigDict(extra="forbid")

    widget_id: str = Field(min_length=1)
    artifact_id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=160)
    position: DashboardPosition
    field_ids: list[str]
    visualization: VisualizationSpec
    semantic_metadata: SemanticDisplayMetadata


class DashboardSpec(BaseModel):
    """Validated declarative dashboard layout with no executable frontend content."""

    model_config = ConfigDict(extra="forbid")

    spec_version: Literal["1.0"] = "1.0"
    title: str = Field(min_length=1, max_length=120)
    purpose: str = Field(min_length=1, max_length=1000)
    grid_columns: int = Field(default=12, ge=1, le=24)
    widgets: list[DashboardWidget] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_widget_layout(self) -> "DashboardSpec":
        widget_ids: set[str] = set()
        occupied: set[tuple[int, int]] = set()
        for widget in self.widgets:
            if widget.widget_id in widget_ids:
                raise ValueError("Dashboard widget identifiers must be unique.")
            widget_ids.add(widget.widget_id)
            position = widget.position
            if position.column + position.column_span > self.grid_columns:
                raise ValueError("A widget exceeds the dashboard grid width.")
            cells = {
                (position.row, column)
                for column in range(position.column, position.column + position.column_span)
            }
            if occupied.intersection(cells):
                raise ValueError("Dashboard widgets cannot overlap.")
            occupied.update(cells)
        return self
