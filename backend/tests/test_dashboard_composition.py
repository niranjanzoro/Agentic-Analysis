import pytest
from pydantic import ValidationError

from app.agents.dashboard_composition import (
    DashboardComposer,
    DashboardCompositionError,
)
from app.agents.visualization_selection import VisualizationSelector
from app.contracts.agents import SemanticIntent
from app.contracts.dashboard import DashboardSource, DashboardWidget
from app.contracts.query_result import QueryResult
from app.contracts.visualization import AnalyticsResult


def _analysis(columns, rows, *, metadata=None, aggregation=None) -> AnalyticsResult:
    intent = SemanticIntent(
        question="Explore the returned measurements",
        aggregation=aggregation,
    )
    result = QueryResult(
        columns=columns,
        rows=rows,
        metadata=metadata or {},
        execution_time_ms=2,
    )
    return AnalyticsResult(
        result=result,
        visualization=VisualizationSelector().select(result, intent),
    )


def test_composes_dashboard_for_four_unrelated_runtime_datasets() -> None:
    sources = [
        DashboardSource(
            artifact_id="artifact-spectrum",
            analysis=_analysis(
                [{"id": "exposure_epoch"}, {"id": "photon_rate"}],
                [
                    {"exposure_epoch": "2026-01-01", "photon_rate": 10.2},
                    {"exposure_epoch": "2026-01-02", "photon_rate": 11.8},
                ],
                metadata={
                    "column_metadata": [
                        {"id": "exposure_epoch", "type": "TIMESTAMP"},
                        {"id": "photon_rate", "type": "DECIMAL"},
                    ]
                },
            ),
            semantic_metadata={
                "title": "Light capture",
                "description": "Photon readings through time.",
                "units": {"photon_rate": "count/s"},
            },
        ),
        DashboardSource(
            artifact_id="artifact-crystal",
            analysis=_analysis(
                [
                    {"id": "crystal_family", "data_type": "nominal"},
                    {"id": "elastic_modulus", "data_type": "quantitative"},
                ],
                [
                    {"crystal_family": "hexagonal", "elastic_modulus": 42.0},
                    {"crystal_family": "cubic", "elastic_modulus": 39.5},
                ],
            ),
        ),
        DashboardSource(
            artifact_id="artifact-tide",
            analysis=_analysis(
                [
                    {"id": "tidal_zone", "data_type": "nominal"},
                    {"id": "ionic_conductivity", "data_type": "quantitative"},
                ],
                [
                    {"tidal_zone": "upper", "ionic_conductivity": 3.2},
                    {"tidal_zone": "lower", "ionic_conductivity": 4.1},
                ],
            ),
            semantic_metadata={"description": "Water sample comparison."},
        ),
        DashboardSource(
            artifact_id="artifact-acoustic",
            analysis=_analysis(
                [{"id": "dominant_frequency", "type": "DOUBLE"}],
                [{"dominant_frequency": 327.4}],
                aggregation="average",
            ),
            semantic_metadata={"units": {"dominant_frequency": "Hz"}},
        ),
    ]
    intent = SemanticIntent(
        question="Compare measurements across the current experiments"
    )

    dashboard = DashboardComposer().compose(intent, sources)

    assert dashboard.title == intent.question
    assert dashboard.purpose == intent.question
    assert len(dashboard.widgets) == 4
    assert [widget.visualization.mark for widget in dashboard.widgets] == [
        "line", "bar", "bar", "number"
    ]
    for widget, source in zip(dashboard.widgets, sources, strict=True):
        result_fields = {
            field_id
            for row in source.analysis.result.rows
            for field_id in row
        }
        assert widget.artifact_id == source.artifact_id
        assert set(widget.field_ids) == result_fields
        assert {
            encoding.field for encoding in widget.visualization.encodings.values()
        } <= result_fields
    assert dashboard.widgets[0].semantic_metadata.units == {"photon_rate": "count/s"}
    assert len({widget.widget_id for widget in dashboard.widgets}) == 4


def test_composer_rejects_a_widget_that_references_an_absent_result_field() -> None:
    analysis = _analysis(
        [{"id": "opaque_signal", "type": "REAL"}],
        [{"opaque_signal": 1.0}],
        aggregation="avg",
    )
    analysis.visualization.encodings["y"].field = "not_returned"
    source = DashboardSource(artifact_id="artifact-one", analysis=analysis)

    with pytest.raises(DashboardCompositionError, match="absent from its result"):
        DashboardComposer().compose(
            SemanticIntent(question="Review the measurement"), [source]
        )


def test_dashboard_contract_rejects_arbitrary_frontend_code() -> None:
    source = DashboardSource(
        artifact_id="artifact-one",
        analysis=_analysis(
            [{"id": "dominant_frequency", "type": "DOUBLE"}],
            [{"dominant_frequency": 327.4}],
            aggregation="average",
        ),
    )
    widget = DashboardComposer().compose(
        SemanticIntent(question="Review the measurement"), [source]
    ).widgets[0].model_dump()
    widget["frontend_code"] = "window.location='untrusted'"

    with pytest.raises(ValidationError, match="frontend_code"):
        DashboardWidget.model_validate(widget)


def test_grid_layout_wraps_widgets_without_overlap() -> None:
    sources = [
        DashboardSource(
            artifact_id=f"artifact-{index}",
            analysis=_analysis(
                [{"id": f"measurement_{index}", "type": "DOUBLE"}],
                [{f"measurement_{index}": float(index)}],
                aggregation="avg",
            ),
        )
        for index in range(5)
    ]
    dashboard = DashboardComposer().compose(
        SemanticIntent(question="Review five measurements"), sources
    )

    cells = [
        (widget.position.row, column)
        for widget in dashboard.widgets
        for column in range(
            widget.position.column,
            widget.position.column + widget.position.column_span,
        )
    ]
    assert len(cells) == len(set(cells))
    assert all(
        widget.position.column_span <= dashboard.grid_columns
        for widget in dashboard.widgets
    )
