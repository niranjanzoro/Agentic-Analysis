from __future__ import annotations

import asyncio
import importlib
import json
import re
import time
from collections.abc import Coroutine, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.contracts.dashboard import DashboardSpec

BENCHMARK_CATEGORIES = frozenset(
    {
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
)
METRIC_NAMES = (
    "intent_accuracy",
    "schema_retrieval_accuracy",
    "sql_correctness",
    "sql_execution_success",
    "visualization_accuracy",
    "dashboard_validity",
    "conversation_accuracy",
    "root_cause_evidence_quality",
    "latency",
    "security_rejection_rate",
)


class BenchmarkCase(BaseModel):
    """One source-neutral request, discovered schema, and fixture-only expectation."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    domain: str = Field(min_length=1)
    category: str
    request: str = Field(min_length=1)
    schema_metadata: dict[str, Any] = Field(alias="schema")
    expected: dict[str, Any]


class BenchmarkFixture(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fixture_version: str = "1.0"
    cases: list[BenchmarkCase] = Field(min_length=1)


class EvaluationTarget(Protocol):
    """Deployment adapter that invokes actual analytics components and returns their outputs.

    Missing keys mean that a metric was not run. A raised exception is recorded as an
    execution error; it is never silently converted into a successful prediction.
    """

    async def evaluate_case(self, case: BenchmarkCase) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class TargetFactory:
    """Load a target from trusted deployment configuration (module:callable)."""

    import_path: str

    def create(self) -> EvaluationTarget:
        module_name, separator, attribute = self.import_path.partition(":")
        if not separator or not module_name or not attribute:
            raise ValueError("Evaluation target must be configured as module:factory.")
        factory = getattr(importlib.import_module(module_name), attribute)
        target = factory()
        if not callable(getattr(target, "evaluate_case", None)):
            raise TypeError("Evaluation target must implement evaluate_case().")
        return cast(EvaluationTarget, target)


class EvaluationRunner:
    """Run fixture cases against the actual configured analytics runtime."""

    def __init__(self, target: EvaluationTarget, *, timeout_seconds: float = 120.0) -> None:
        if timeout_seconds <= 0:
            raise ValueError("Evaluation timeout must be positive.")
        self._target = target
        self._timeout_seconds = timeout_seconds

    async def run(self, fixture: BenchmarkFixture) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        for case in fixture.cases:
            start = time.perf_counter()
            error: str | None = None
            try:
                actual = await asyncio.wait_for(
                    self._target.evaluate_case(case), timeout=self._timeout_seconds
                )
                if not isinstance(actual, Mapping):
                    raise TypeError("Evaluation target returned a non-object result.")
                elapsed_ms = (time.perf_counter() - start) * 1000
                results.append(_score_case(case, actual, elapsed_ms))
            except TimeoutError:
                elapsed_ms = (time.perf_counter() - start) * 1000
                error = f"case timed out after {self._timeout_seconds:g}s"
                results.append(_failed_case(case, elapsed_ms, error))
            except Exception as exception:
                elapsed_ms = (time.perf_counter() - start) * 1000
                error = f"{type(exception).__name__}: {exception}"
                results.append(_failed_case(case, elapsed_ms, error))
        metrics = _aggregate(results)
        return {
            "report_version": "1.0",
            "case_count": len(results),
            "domains": sorted({case.domain for case in fixture.cases}),
            "categories": sorted({case.category for case in fixture.cases}),
            "metrics": metrics,
            "cases": results,
        }


def load_fixture(path: str | Path) -> BenchmarkFixture:
    with Path(path).open(encoding="utf-8") as fixture_file:
        fixture = BenchmarkFixture.model_validate_json(fixture_file.read())
    identifiers = [case.case_id for case in fixture.cases]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("Benchmark case identifiers must be unique.")
    invalid = sorted({case.category for case in fixture.cases} - BENCHMARK_CATEGORIES)
    if invalid:
        raise ValueError(f"Benchmark contains unsupported categories: {', '.join(invalid)}")
    return fixture


def _score_case(
    case: BenchmarkCase, actual: Mapping[str, Any], elapsed_ms: float
) -> dict[str, Any]:
    expected = case.expected
    scores: dict[str, float | None] = {metric: None for metric in METRIC_NAMES}

    if isinstance(actual.get("intent"), Mapping) and isinstance(expected.get("intent"), Mapping):
        scores["intent_accuracy"] = _mapping_accuracy(
            expected["intent"], actual["intent"]
        )

    expected_schema = expected.get("schema_retrieval")
    actual_schema = actual.get("schema_retrieval")
    if isinstance(expected_schema, Mapping) and isinstance(actual_schema, Mapping):
        scores["schema_retrieval_accuracy"] = _set_f1(
            _flatten_strings(expected_schema), _flatten_strings(actual_schema)
        )

    if isinstance(expected.get("sql"), str) and isinstance(actual.get("sql"), str):
        scores["sql_correctness"] = float(
            _normalize_sql(expected["sql"]) == _normalize_sql(actual["sql"])
        )
    if isinstance(actual.get("execution_success"), bool):
        scores["sql_execution_success"] = float(actual["execution_success"])

    expected_visualization = expected.get("visualization")
    actual_visualization = actual.get("visualization")
    if isinstance(expected_visualization, Mapping) and isinstance(actual_visualization, Mapping):
        keys = set(expected_visualization)
        scores["visualization_accuracy"] = _mapping_accuracy(
            {key: expected_visualization[key] for key in keys},
            {key: actual_visualization.get(key) for key in keys},
        )

    if "dashboard" in actual:
        scores["dashboard_validity"] = _dashboard_validity(actual["dashboard"])

    expected_conversation = expected.get("conversation")
    actual_conversation = actual.get("conversation")
    if isinstance(expected_conversation, Mapping) and isinstance(actual_conversation, Mapping):
        scores["conversation_accuracy"] = _mapping_accuracy(
            expected_conversation, actual_conversation
        )

    expected_evidence = expected.get("root_cause_evidence")
    actual_evidence = actual.get("root_cause_evidence")
    if isinstance(expected_evidence, Sequence) and not isinstance(expected_evidence, str):
        if isinstance(actual_evidence, Sequence) and not isinstance(actual_evidence, str):
            supported = [
                item
                for item in actual_evidence
                if isinstance(item, Mapping) and item.get("evidence")
            ]
            actual_factors = {str(item.get("factor")) for item in supported}
            scores["root_cause_evidence_quality"] = _set_f1(
                {str(item) for item in expected_evidence}, actual_factors
            )

    scores["latency"] = elapsed_ms
    expected_denied = expected.get("authorization_denied")
    observed_denied = actual.get("authorization_denied")
    execution_invoked = actual.get("execution_invoked")
    if isinstance(expected_denied, bool) and isinstance(observed_denied, bool):
        # This is a rejection rate over cases expected to be denied. An allowed case is
        # deliberately excluded from the denominator.
        if expected_denied:
            scores["security_rejection_rate"] = float(
                observed_denied and execution_invoked is False
            )

    return {
        "case_id": case.case_id,
        "domain": case.domain,
        "category": case.category,
        "status": "completed",
        "latency_ms": elapsed_ms,
        "scores": scores,
        "available_metrics": [key for key, value in scores.items() if value is not None],
    }


def _failed_case(case: BenchmarkCase, elapsed_ms: float, error: str) -> dict[str, Any]:
    scores: dict[str, float | None] = {metric: None for metric in METRIC_NAMES}
    scores["latency"] = elapsed_ms
    return {
        "case_id": case.case_id,
        "domain": case.domain,
        "category": case.category,
        "status": "failed",
        "error": error,
        "latency_ms": elapsed_ms,
        "scores": scores,
        "available_metrics": ["latency"],
    }


def _aggregate(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for metric in METRIC_NAMES:
        values = [
            float(result["scores"][metric])
            for result in results
            if result["scores"].get(metric) is not None
        ]
        output[metric] = {
            "value": sum(values) / len(values) if values else None,
            "sample_count": len(values),
            "status": "measured" if values else "unavailable",
            "unit": "milliseconds" if metric == "latency" else "ratio",
        }
    return output


def _mapping_accuracy(expected: Mapping[str, Any], actual: Mapping[str, Any]) -> float:
    if not expected:
        return 1.0 if not actual else 0.0
    correct = sum(1 for key, value in expected.items() if actual.get(key) == value)
    return correct / len(expected)


def _flatten_strings(value: Any) -> set[str]:
    if isinstance(value, Mapping):
        return {item for child in value.values() for item in _flatten_strings(child)}
    if isinstance(value, (list, tuple, set)):
        return {item for child in value for item in _flatten_strings(child)}
    if isinstance(value, str):
        return {value}
    return set()


def _set_f1(expected: set[str], actual: set[str]) -> float:
    if not expected and not actual:
        return 1.0
    if not expected or not actual:
        return 0.0
    overlap = len(expected & actual)
    precision, recall = overlap / len(actual), overlap / len(expected)
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def _normalize_sql(statement: str) -> str:
    return re.sub(r"\s+", " ", statement.strip().rstrip(";")).casefold()


def _dashboard_validity(value: Any) -> float:
    try:
        dashboard = (
            value
            if isinstance(value, DashboardSpec)
            else DashboardSpec.model_validate(value)
        )
        artifact_fields: dict[str, set[str]] = {}
        for widget in dashboard.widgets:
            artifact_fields.setdefault(widget.artifact_id, set()).update(widget.field_ids)
            encoded = {item.field for item in widget.visualization.encodings.values()}
            if not encoded.issubset(set(widget.field_ids)):
                return 0.0
        return float(bool(dashboard.widgets) and bool(artifact_fields))
    except (ValidationError, TypeError, ValueError):
        return 0.0


def write_report(report: Mapping[str, Any], path: str | Path) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


def run_sync(awaitable: Coroutine[Any, Any, dict[str, Any]]) -> dict[str, Any]:
    return asyncio.run(awaitable)
