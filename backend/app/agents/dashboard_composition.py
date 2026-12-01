from collections.abc import Mapping, Sequence
from uuid import uuid4

from app.contracts.agents import SemanticIntent
from app.contracts.dashboard import (
    DashboardPosition,
    DashboardSource,
    DashboardSpec,
    DashboardWidget,
)
from app.contracts.visualization import VisualizationMark


class DashboardCompositionError(ValueError):
    pass


class DashboardComposer:
    """Compose a validated dashboard from runtime analytics artifacts."""

    def __init__(self, *, grid_columns: int = 12, max_widgets: int = 24) -> None:
        if not 1 <= grid_columns <= 24 or max_widgets < 1:
            raise ValueError("Dashboard grid and widget limits are invalid.")
        self._grid_columns = grid_columns
        self._max_widgets = max_widgets

    def compose(
        self,
        intent: SemanticIntent,
        sources: Sequence[DashboardSource],
    ) -> DashboardSpec:
        if not sources:
            raise DashboardCompositionError("At least one analysis result is required.")
        if len(sources) > self._max_widgets:
            raise DashboardCompositionError(
                "The requested dashboard exceeds the configured widget limit."
            )
        artifact_ids = [source.artifact_id for source in sources]
        if len(set(artifact_ids)) != len(artifact_ids):
            raise DashboardCompositionError("Dashboard artifact identifiers must be unique.")

        widgets: list[DashboardWidget] = []
        row = 0
        column = 0
        for source in sources:
            available_fields = _result_fields(source)
            spec = source.analysis.visualization
            referenced_fields = {encoding.field for encoding in spec.encodings.values()}
            missing = referenced_fields - available_fields
            if missing:
                raise DashboardCompositionError(
                    "A visualization references fields absent from its result."
                )
            unknown_units = set(source.semantic_metadata.units) - available_fields
            if unknown_units:
                raise DashboardCompositionError(
                    "Semantic unit metadata must reference fields in its result."
                )

            span = _column_span(spec.mark, self._grid_columns)
            if column + span > self._grid_columns:
                row += 1
                column = 0
            position = DashboardPosition(
                row=row, column=column, column_span=span
            )
            widgets.append(
                DashboardWidget(
                    widget_id=uuid4().hex,
                    artifact_id=source.artifact_id,
                    title=_widget_title(source),
                    position=position,
                    field_ids=sorted(available_fields),
                    visualization=spec,
                    semantic_metadata=source.semantic_metadata,
                )
            )
            column += span
            if column >= self._grid_columns:
                row += 1
                column = 0

        purpose = intent.question.strip()
        return DashboardSpec(
            title=_dashboard_title(purpose),
            purpose=purpose,
            grid_columns=self._grid_columns,
            widgets=widgets,
        )


def _result_fields(source: DashboardSource) -> set[str]:
    fields: set[str] = set()
    for column in source.analysis.result.columns:
        if isinstance(column, str):
            fields.add(column)
        elif isinstance(column, Mapping):
            field_id = column.get("id", column.get("name"))
            if isinstance(field_id, str) and field_id:
                fields.add(field_id)
    for result_row in source.analysis.result.rows:
        fields.update(key for key in result_row if isinstance(key, str))
    return fields


def _column_span(mark: VisualizationMark, grid_columns: int) -> int:
    if mark == "number":
        return min(3, grid_columns)
    if mark == "table":
        return grid_columns
    return max(1, grid_columns // 2)


def _dashboard_title(purpose: str) -> str:
    if not purpose:
        raise DashboardCompositionError("A non-empty user intent is required.")
    title = purpose.splitlines()[0].strip()
    return title if len(title) <= 120 else title[:117].rstrip() + "..."


def _widget_title(source: DashboardSource) -> str:
    if source.semantic_metadata.title and source.semantic_metadata.title.strip():
        return source.semantic_metadata.title.strip()
    encodings = source.analysis.visualization.encodings
    x, y = encodings.get("x"), encodings.get("y")
    if x and y:
        return f"{y.title or y.field} by {x.title or x.field}"
    if y:
        return y.title or y.field
    return f"{source.analysis.visualization.task.title()} results"
