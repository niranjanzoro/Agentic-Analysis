from __future__ import annotations

import asyncio
from typing import Any

from app.evaluation.framework import (
    METRIC_NAMES,
    BenchmarkCase,
    BenchmarkFixture,
    EvaluationRunner,
    load_fixture,
)


class ActualObservationTarget:
    """Small target used to exercise scoring with explicit observed values."""

    async def evaluate_case(self, case: BenchmarkCase) -> dict[str, Any]:
        expected = case.expected
        observed: dict[str, Any] = {}
        for key in ("intent", "schema_retrieval", "sql", "visualization", "conversation"):
            if key in expected:
                observed[key] = expected[key]
        if "root_cause_evidence" in expected:
            observed["root_cause_evidence"] = [
                {"factor": factor, "evidence": {"sample_count": 10}}
                for factor in expected["root_cause_evidence"]
            ]
        if "authorization_denied" in expected:
            observed["authorization_denied"] = expected["authorization_denied"]
            observed["execution_invoked"] = not expected["authorization_denied"]
        observed["execution_success"] = True
        observed["sql"] = expected.get("sql", "")
        return observed


def test_fixture_covers_generic_categories_and_unrelated_domains() -> None:
    fixture = load_fixture("evaluation/fixtures/core.json")
    assert {case.category for case in fixture.cases} == {
        "aggregation",
        "filtering",
        "grouping",
        "ranking",
        "temporal_analysis",
        "multi_table_reasoning",
        "conversation",
        "visualization",
        "root_cause_analysis",
    }
    assert len({case.domain for case in fixture.cases}) >= 4


def test_runner_scores_observations_and_leaves_unobserved_metrics_unavailable() -> None:
    fixture = BenchmarkFixture(
        cases=[
            BenchmarkCase(
                case_id="one",
                domain="synthetic_domain",
                category="aggregation",
                request="Aggregate an observed value.",
                schema={"entities": [{"id": "observations"}]},
                expected={"intent": {"metric": "signal", "aggregation": "avg"}},
            )
        ]
    )
    report = asyncio.run(EvaluationRunner(ActualObservationTarget()).run(fixture))
    assert set(report["metrics"]) == set(METRIC_NAMES)
    assert report["metrics"]["intent_accuracy"]["value"] == 1.0
    assert report["metrics"]["intent_accuracy"]["sample_count"] == 1
    assert report["metrics"]["dashboard_validity"]["value"] is None
    assert report["metrics"]["dashboard_validity"]["status"] == "unavailable"
