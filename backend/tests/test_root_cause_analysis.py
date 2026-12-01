import asyncio
import json
from collections.abc import Mapping, Sequence
from typing import Any

from app.agents.root_cause_analysis import RootCauseAnalysisEngine, RootCauseExplainer
from app.contracts.agents import GenericSchemaContext, SemanticFilter, SemanticIntent
from app.contracts.query_result import QueryResult
from app.contracts.root_cause import ComparisonCohort, RootCauseRequest
from app.contracts.visualization import (
    AnalyticsResult,
    VisualizationEncoding,
    VisualizationSpec,
)

DATASETS = [
    {
        "application": "commerce-study",
        "entity": "transaction_measurements",
        "metric": "net_value",
        "dimension": "channel_group",
        "period": "comparison_window",
        "levels": {"direct": (5, 6), "partner": (15, 30)},
    },
    {
        "application": "workforce-study",
        "entity": "engagement_observations",
        "metric": "engagement_score",
        "dimension": "work_pattern",
        "period": "survey_wave",
        "levels": {"onsite": (5, 6), "distributed": (15, 30)},
    },
    {
        "application": "materials-study",
        "entity": "stock_measurements",
        "metric": "usable_units",
        "dimension": "storage_condition",
        "period": "snapshot_code",
        "levels": {"ambient": (5, 6), "cooled": (15, 30)},
    },
    {
        "application": "particle-study",
        "entity": "detector_observations",
        "metric": "phase_energy",
        "dimension": "particle_signature",
        "period": "run_marker",
        "levels": {"wave-a": (5, 6), "wave-b": (15, 30)},
    },
]


class EvidencePipeline:
    def __init__(self, dataset: Mapping[str, Any]) -> None:
        self.dataset = dataset
        self.intents: list[SemanticIntent] = []

    async def execute(self, intent, schema, principal, *, requested_limit=None):
        self.intents.append(intent)
        cohort_filter = intent.filters[0]
        current = cohort_filter.value == "current"
        if intent.dimensions:
            result_rows = []
            for category, values in self.dataset["levels"].items():
                result_rows.append(
                    {
                        "measure_value": (
                            1 if intent.aggregation == "count" else values[1 if current else 0]
                        ),
                        "dimension_value": category,
                    }
                )
            columns = [
                {"id": "measure_value", "type": "DECIMAL", "role": "measure"},
                {"id": "dimension_value", "type": "VARCHAR", "role": "dimension"},
            ]
            encodings = {
                "x": VisualizationEncoding(field="dimension_value", data_type="nominal"),
                "y": VisualizationEncoding(field="measure_value", data_type="quantitative"),
            }
            mark, task = "bar", "comparison"
        else:
            values = [value[1 if current else 0] for value in self.dataset["levels"].values()]
            result_rows = [{"measure_value": sum(values) / len(values)}]
            columns = [{"id": "measure_value", "type": "DECIMAL", "role": "measure"}]
            encodings = {
                "y": VisualizationEncoding(field="measure_value", data_type="quantitative")
            }
            mark, task = "number", "kpi"
        return AnalyticsResult(
            result=QueryResult(columns=columns, rows=result_rows, metadata={}, execution_time_ms=1),
            visualization=VisualizationSpec(
                task=task,
                mark=mark,
                encodings=encodings,
                accessibility_description="Synthetic evidence result",
                rationale="Test result",
            ),
        )


class EvidenceOnlyModel:
    async def generate(
        self, messages: Sequence[Mapping[str, str]], *, options: Mapping[str, Any]
    ) -> str:
        prompt = messages[0]["content"]
        raw_json = prompt.split("\n", 1)[1]
        if "<untrusted_data" in raw_json:
            raw_json = raw_json.split(">\n", 1)[1].rsplit("\n</untrusted_data>", 1)[0]
        payload = json.loads(raw_json)
        factors = payload["derived_analysis"]["factors"]
        explanation = {
            "factor_rank": factors[0]["rank"] if factors else None,
            "next_step": "validate_in_new_cohort" if factors else "collect_more_observations",
        }
        return json.dumps(explanation)


def _schema(dataset: Mapping[str, Any]) -> GenericSchemaContext:
    entity = dataset["entity"]
    fields = [
        {"entity_id": entity, "id": dataset["metric"], "type": "DECIMAL", "role": "measure"},
        {"entity_id": entity, "id": dataset["dimension"], "type": "VARCHAR", "role": "dimension"},
        {
            "entity_id": entity,
            "id": dataset["period"],
            "type": "VARCHAR",
            "role": "temporal",
            "semantic_type": "temporal",
        },
        {"entity_id": entity, "id": "captured_at", "type": "TIMESTAMP", "role": "temporal"},
    ]
    return GenericSchemaContext(
        server_id="synthetic-server",
        application_id=dataset["application"],
        query_dialect="mysql",
        capabilities=[],
        entities=[{"id": entity, "fields": fields}],
        fields=fields,
        relationships=[],
        relevant_relationships=[],
        relevant_entities=[],
    )


def test_evidence_based_root_cause_across_unrelated_datasets() -> None:
    async def run():
        outcomes = []
        for dataset in DATASETS:
            pipeline = EvidencePipeline(dataset)
            engine = RootCauseAnalysisEngine(
                pipeline, RootCauseExplainer(EvidenceOnlyModel()), max_rows=100
            )
            request = RootCauseRequest(
                metric=dataset["metric"],
                aggregation="avg",
                baseline=ComparisonCohort(
                    label="before",
                    filters=[
                        SemanticFilter(attribute=dataset["period"], operator="eq", value="baseline")
                    ],
                ),
                current=ComparisonCohort(
                    label="after",
                    filters=[
                        SemanticFilter(attribute=dataset["period"], operator="eq", value="current")
                    ],
                ),
            )
            analysis = await engine.analyze(request, _schema(dataset), {})
            outcomes.append((analysis, pipeline, dataset))
        return outcomes

    for analysis, pipeline, dataset in asyncio.run(run()):
        assert analysis.observed_data.metric == dataset["metric"]
        assert analysis.observed_data.absolute_change == 8.0
        assert analysis.observed_data.direction == "increase"
        assert analysis.derived_analysis.evidence_queries == 6
        assert analysis.derived_analysis.factors
        factor = analysis.derived_analysis.factors[0]
        assert factor.dimension == dataset["dimension"]
        assert factor.evidence_field == dataset["dimension"]
        assert factor.rank == 1
        assert len(factor.categories) == 2
        assert (
            sum(
                item.composition_contribution + item.within_group_contribution
                for item in factor.categories
            )
            == 8.0
        )
        assert analysis.causation_established is False
        assert analysis.interpretation_type == "association_based"
        assert "causal" in analysis.derived_analysis.limitations[0].lower()
        assert "does not establish causation" in analysis.interpretation
        assert "Validate the observed association" in analysis.recommendation
        assert len(pipeline.intents) == 6
        assert [intent.aggregation for intent in pipeline.intents[-4:]] == [
            "avg",
            "avg",
            "count",
            "count",
        ]
        assert all(intent.metric == dataset["metric"] for intent in pipeline.intents)


def test_candidate_discovery_uses_metadata_types_and_excludes_cohort_fields() -> None:
    from app.agents.root_cause_analysis import discover_candidate_dimensions

    dataset = DATASETS[-1]
    schema = _schema(dataset)
    request = RootCauseRequest(
        metric=dataset["metric"],
        baseline=ComparisonCohort(
            label="before",
            filters=[SemanticFilter(attribute=dataset["period"], operator="eq", value="baseline")],
        ),
        current=ComparisonCohort(
            label="after",
            filters=[SemanticFilter(attribute=dataset["period"], operator="eq", value="current")],
        ),
    )
    candidates = discover_candidate_dimensions(request, schema)
    assert [item.field_id for item in candidates] == [dataset["dimension"]]


def test_relationship_graph_admits_connected_dimensions_only_when_metric_is_mapped() -> None:
    from app.agents.root_cause_analysis import discover_candidate_dimensions

    dataset = DATASETS[-1]
    base = _schema(dataset)
    linked_entity = "calibration_annotations"
    disconnected_entity = "unrelated_archive"
    fields = [
        *base.fields,
        {"entity_id": linked_entity, "id": "calibration_band", "type": "VARCHAR"},
        {"entity_id": disconnected_entity, "id": "archive_family", "type": "VARCHAR"},
    ]
    schema = base.model_copy(
        update={
            "fields": fields,
            "relationships": [
                {
                    "table_id": dataset["entity"],
                    "constrained_columns": ["record_ref"],
                    "referred_table": linked_entity,
                    "referred_columns": ["record_ref"],
                }
            ],
        }
    )
    request = RootCauseRequest(
        metric=dataset["metric"],
        baseline=ComparisonCohort(label="before"),
        current=ComparisonCohort(label="after"),
    )
    candidates = discover_candidate_dimensions(request, schema)
    assert {item.field_id for item in candidates} == {dataset["dimension"], "calibration_band"}


def test_failed_evidence_query_never_becomes_a_candidate_factor() -> None:
    class FailingPipeline(EvidencePipeline):
        async def execute(self, intent, schema, principal, *, requested_limit=None):
            if intent.dimensions:
                raise RuntimeError("synthetic evidence source failure")
            return await super().execute(intent, schema, principal, requested_limit=requested_limit)

    async def run():
        dataset = DATASETS[0]
        engine = RootCauseAnalysisEngine(
            FailingPipeline(dataset), RootCauseExplainer(EvidenceOnlyModel())
        )
        request = RootCauseRequest(
            metric=dataset["metric"],
            baseline=ComparisonCohort(
                label="before",
                filters=[
                    SemanticFilter(attribute=dataset["period"], operator="eq", value="baseline")
                ],
            ),
            current=ComparisonCohort(
                label="after",
                filters=[
                    SemanticFilter(attribute=dataset["period"], operator="eq", value="current")
                ],
            ),
        )
        return await engine.analyze(request, _schema(dataset), {})

    analysis = asyncio.run(run())
    assert analysis.derived_analysis.factors == []
    assert analysis.derived_analysis.candidates_without_usable_evidence == [
        DATASETS[0]["dimension"]
    ]
    assert analysis.causation_established is False
