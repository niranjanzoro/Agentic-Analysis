from decimal import Decimal

from app.agents.visualization_selection import VisualizationSelector
from app.contracts.agents import GenericSchemaContext, SemanticIntent
from app.contracts.query_plan import FieldReference, SemanticQueryPlan
from app.contracts.query_result import QueryResult
from app.contracts.visualization import VisualizationSpec


def _intent(**updates) -> SemanticIntent:
    return SemanticIntent(question="Show the measured values", **updates)


def _plan(
    dimensions: list[tuple[str, str]] = (),
    *,
    metric: tuple[str, str] | None = ("observations", "radiance"),
    aggregation: str | None = "avg",
) -> SemanticQueryPlan:
    return SemanticQueryPlan(
        server_id="runtime-source",
        application_id="runtime-application",
        base_entity_id="observations",
        metric=(
            FieldReference(entity_id=metric[0], field_id=metric[1])
            if metric
            else None
        ),
        dimensions=[
            FieldReference(entity_id=entity, field_id=field)
            for entity, field in dimensions
        ],
        aggregation=aggregation,
    )


def test_temporal_measure_selects_trend_for_unrelated_fields() -> None:
    result = QueryResult(
        columns=[{"id": "capture_slot"}, {"id": "light_output"}],
        rows=[
            {"capture_slot": "2026-01-01", "light_output": 1.5},
            {"capture_slot": "2026-01-02", "light_output": 2.5},
        ],
        metadata={
            "column_metadata": [
                {"id": "capture_slot", "type": "TIMESTAMP", "label": "Capture time"},
                {"id": "light_output", "type": "DECIMAL", "label": "Spectral energy"},
            ]
        },
        execution_time_ms=1,
    )

    spec = VisualizationSelector().select(result, _intent(time_range="recent"))

    assert spec.mark == "line"
    assert spec.task == "trend"
    assert spec.encodings["x"].field == "capture_slot"
    assert spec.encodings["y"].data_type == "quantitative"
    assert spec.accessibility_description.startswith("Line view")


def test_categorical_comparison_uses_cardinality_and_falls_back_when_dense() -> None:
    selector = VisualizationSelector(max_categories=3)
    comparison = QueryResult(
        columns=[
            {"id": "material_code", "data_type": "nominal"},
            {"id": "thermal_load", "data_type": "quantitative"},
        ],
        rows=[
            {"material_code": "ceramic", "thermal_load": 4.2},
            {"material_code": "polymer", "thermal_load": 2.8},
        ],
        metadata={},
        execution_time_ms=0,
    )
    dense = QueryResult(
        columns=[
            {"id": "sensor_tag", "data_type": "nominal"},
            {"id": "drift_value", "data_type": "quantitative"},
        ],
        rows=[
            {"sensor_tag": "s1", "drift_value": 1.0},
            {"sensor_tag": "s2", "drift_value": 1.2},
            {"sensor_tag": "s3", "drift_value": 1.3},
            {"sensor_tag": "s4", "drift_value": 1.6},
        ],
        metadata={},
        execution_time_ms=0,
    )

    assert selector.select(comparison, _intent()).mark == "bar"
    assert selector.select(dense, _intent()).mark == "table"


def test_single_numeric_aggregate_selects_kpi() -> None:
    result = QueryResult(
        columns=[{"id": "mean_signal", "type": "DOUBLE", "role": "measure"}],
        rows=[{"mean_signal": Decimal("7.25")}],
        metadata={"row_count": 1},
        execution_time_ms=0,
    )

    spec = VisualizationSelector().select(
        result, _intent(aggregation="average", metric="mean signal")
    )

    assert spec.mark == "number"
    assert spec.task == "kpi"
    assert spec.encodings["y"].field == "mean_signal"


def test_unaggregated_single_value_remains_a_table() -> None:
    result = QueryResult(
        columns=[{"id": "single_reading", "type": "REAL"}],
        rows=[{"single_reading": 7.25}],
        metadata={},
        execution_time_ms=0,
    )

    assert VisualizationSelector().select(result, _intent()).mark == "table"


def test_plan_and_discovered_metadata_attach_types_to_result_aliases() -> None:
    schema = GenericSchemaContext.model_validate(
        {
            "server_id": "runtime-source",
            "application_id": "runtime-application",
            "query_dialect": "mysql",
            "capabilities": [],
            "entities": [{"id": "field_record"}],
            "fields": [
                {
                    "entity_id": "field_record",
                    "id": "observation_time",
                    "type": "DATETIME",
                },
                {
                    "entity_id": "field_record",
                    "id": "photon_flux",
                    "type": "DECIMAL",
                },
            ],
            "relationships": [],
            "relevant_relationships": [],
            "relevant_entities": [],
        }
    )
    result = QueryResult(
        columns=[{"id": "measure_result"}, {"id": "dimension_1"}],
        rows=[
            {"measure_result": 4.0, "dimension_1": "2026-04-01T00:00:00"},
            {"measure_result": 6.0, "dimension_1": "2026-04-02T00:00:00"},
        ],
        metadata={},
        execution_time_ms=1,
    )
    plan = _plan([("field_record", "observation_time")])

    spec = VisualizationSelector().select(
        result, _intent(time_range="recent"), plan=plan, schema=schema
    )

    assert spec.mark == "line"
    assert spec.encodings["x"].field == "dimension_1"
    assert spec.encodings["y"].field == "measure_result"


def test_unknown_and_empty_results_fall_back_safely() -> None:
    selector = VisualizationSelector()
    unknown = QueryResult(
        columns=[{"id": "opaque_a"}, {"id": "opaque_b"}],
        rows=[{"opaque_a": {"x": 1}, "opaque_b": ["u", "v"]}],
        metadata={},
        execution_time_ms=0,
    )
    empty = QueryResult(columns=[], rows=[], metadata={}, execution_time_ms=0)

    assert selector.select(unknown, _intent()).mark == "table"
    assert selector.select(empty, _intent()).task == "empty"


def test_visualization_contract_accepts_new_renderer_marks() -> None:
    spec = VisualizationSpec(
        task="matrix_analysis",
        mark="matrix",
        encodings={},
        accessibility_description="A trusted matrix renderer output.",
        rationale="The renderer was selected by an injected extension.",
    )
    assert spec.mark == "matrix"
