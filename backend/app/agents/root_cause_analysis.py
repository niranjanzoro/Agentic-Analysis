from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from app.agents.prompt_safety import UNTRUSTED_DATA_INSTRUCTION, frame_untrusted_data
from app.agents.query_pipeline import AnalyticsQueryPipeline
from app.contracts.agents import GenericSchemaContext, SemanticFilter, SemanticIntent
from app.contracts.root_cause import (
    CandidateFactor,
    CategoryEvidence,
    MetricChangeEvidence,
    RootCauseAnalysis,
    RootCauseDerivedAnalysis,
    RootCauseRequest,
)
from app.contracts.visualization import AnalyticsResult
from app.providers.interfaces import LanguageModelProvider


class RootCauseAnalysisError(ValueError):
    pass


class Explanation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    factor_rank: int | None = None
    next_step: Literal[
        "validate_in_new_cohort", "collect_more_observations", "design_controlled_test"
    ]


class RootCauseExplainer:
    """Converts ranked evidence into cautious narrative, without discovering factors."""

    def __init__(
        self,
        language_model: LanguageModelProvider,
        options: Mapping[str, Any] | None = None,
    ) -> None:
        self._language_model = language_model
        self._options = dict(options or {})

    async def explain(
        self,
        observed: MetricChangeEvidence,
        derived: RootCauseDerivedAnalysis,
    ) -> Explanation:
        payload = {
            "observed_data": observed.model_dump(mode="json"),
            "derived_analysis": derived.model_dump(mode="json"),
        }
        prompt = (
            "Use only the supplied observed and derived evidence. Return JSON with factor_rank "
            "(one of the listed ranks, or null if none are supported) and next_step (one of "
            "validate_in_new_cohort, collect_more_observations, design_controlled_test). Do not "
            "write claims, add factors, values, causes, or evidence. This is observational data; "
            "causation is not established.\n"
            f"{UNTRUSTED_DATA_INSTRUCTION}\n"
            + frame_untrusted_data("root_cause_evidence", payload)
        )
        raw = await self._language_model.generate(
            [{"role": "user", "content": prompt}],
            options=self._options,
        )
        try:
            return Explanation.model_validate(json.loads(raw))
        except (json.JSONDecodeError, ValidationError) as error:
            raise RootCauseAnalysisError(
                "The explanation provider returned an invalid response."
            ) from error


class EvidencePipeline(Protocol):
    async def execute(
        self,
        intent: SemanticIntent,
        schema: GenericSchemaContext,
        principal: Mapping[str, Any],
        *,
        requested_limit: int | None = None,
    ) -> AnalyticsResult: ...


class RootCauseAnalysisEngine:
    """Finds generic candidate dimensions and ranks measured cohort associations."""

    def __init__(
        self,
        pipeline: EvidencePipeline | AnalyticsQueryPipeline,
        explainer: RootCauseExplainer,
        *,
        max_rows: int = 1000,
    ) -> None:
        if max_rows < 2:
            raise ValueError("Root-cause evidence row limit must be at least two.")
        self._pipeline = pipeline
        self._explainer = explainer
        self._max_rows = max_rows

    async def analyze(
        self,
        request: RootCauseRequest,
        schema: GenericSchemaContext,
        principal: Mapping[str, Any],
    ) -> RootCauseAnalysis:
        discovered_candidates = discover_candidate_dimensions(request, schema)
        candidates = discovered_candidates[: request.max_candidates]
        evidence_queries = 0

        async def query(
            dimension: str | None,
            cohort_filters: list[SemanticFilter],
            time_range: str | None,
            cohort_label: str,
            *,
            aggregation: str | None = None,
        ) -> AnalyticsResult:
            nonlocal evidence_queries
            evidence_queries += 1
            intent = SemanticIntent(
                metric=request.metric,
                dimensions=[dimension] if dimension else [],
                filters=cohort_filters,
                time_range=time_range,
                aggregation=aggregation or request.aggregation,
                question=(
                    f"Compare {request.metric} for {cohort_label}"
                    + (f" by {dimension}" if dimension else "")
                ),
            )
            return await self._pipeline.execute(
                intent, schema, principal, requested_limit=self._max_rows
            )

        baseline_result = await query(
            None,
            request.baseline.filters,
            request.baseline.time_range,
            request.baseline.label,
        )
        current_result = await query(
            None,
            request.current.filters,
            request.current.time_range,
            request.current.label,
        )
        baseline_value = _aggregate_number(baseline_result)
        current_value = _aggregate_number(current_result)
        if baseline_value is None or current_value is None:
            raise RootCauseAnalysisError(
                "The comparison cohorts must each return one numeric aggregate."
            )
        delta = current_value - baseline_value
        relative = delta / abs(baseline_value) if baseline_value != 0 else None
        observed = MetricChangeEvidence(
            metric=request.metric,
            aggregation=request.aggregation,
            baseline_label=request.baseline.label,
            baseline_value=baseline_value,
            current_label=request.current.label,
            current_value=current_value,
            absolute_change=delta,
            relative_change=relative,
            direction="increase" if delta > 0 else "decrease" if delta < 0 else "unchanged",
        )

        ranked: list[tuple[float, CandidateFactor]] = []
        unusable: list[str] = []
        for candidate in candidates:
            try:
                baseline_breakdown = await query(
                    candidate.semantic_name,
                    request.baseline.filters,
                    request.baseline.time_range,
                    request.baseline.label,
                )
                current_breakdown = await query(
                    candidate.semantic_name,
                    request.current.filters,
                    request.current.time_range,
                    request.current.label,
                )
                baseline_counts_result = await query(
                    candidate.semantic_name,
                    request.baseline.filters,
                    request.baseline.time_range,
                    request.baseline.label,
                    aggregation="count",
                )
                current_counts_result = await query(
                    candidate.semantic_name,
                    request.current.filters,
                    request.current.time_range,
                    request.current.label,
                    aggregation="count",
                )
                if any(
                    result.result.metadata.get("truncated") is True
                    for result in (
                        baseline_breakdown,
                        current_breakdown,
                        baseline_counts_result,
                        current_counts_result,
                    )
                ):
                    unusable.append(candidate.semantic_name)
                    continue
                baseline_levels = _breakdown(baseline_breakdown)
                current_levels = _breakdown(current_breakdown)
                baseline_counts = _breakdown(baseline_counts_result)
                current_counts = _breakdown(current_counts_result)
                levels = sorted(baseline_levels.keys() | current_levels.keys())
                baseline_total = sum(baseline_counts.values())
                current_total = sum(current_counts.values())
                if (
                    not levels
                    or baseline_total <= 0
                    or current_total <= 0
                    or not baseline_counts
                    or not current_counts
                ):
                    unusable.append(candidate.semantic_name)
                    continue
                categories: list[CategoryEvidence] = []
                for level in levels:
                    baseline_metric = baseline_levels.get(level, current_levels.get(level))
                    current_metric = current_levels.get(level, baseline_levels.get(level))
                    if baseline_metric is None or current_metric is None:
                        continue
                    baseline_count = baseline_counts.get(level, 0.0)
                    current_count = current_counts.get(level, 0.0)
                    baseline_share = baseline_count / baseline_total
                    current_share = current_count / current_total
                    categories.append(
                        CategoryEvidence(
                            category=level,
                            baseline_value=baseline_metric,
                            current_value=current_metric,
                            change=current_metric - baseline_metric,
                            baseline_count=baseline_count,
                            current_count=current_count,
                            baseline_share=baseline_share,
                            current_share=current_share,
                            composition_contribution=(current_share - baseline_share)
                            * (current_metric + baseline_metric)
                            / 2,
                            within_group_contribution=(current_metric - baseline_metric)
                            * (current_share + baseline_share)
                            / 2,
                        )
                    )
                if not categories:
                    unusable.append(candidate.semantic_name)
                    continue
                score = sum(
                    abs(item.composition_contribution + item.within_group_contribution)
                    for item in categories
                )
                if score <= 0:
                    unusable.append(candidate.semantic_name)
                    continue
                ranked.append(
                    (
                        score,
                        CandidateFactor(
                            dimension=candidate.semantic_name,
                            evidence_entity=candidate.entity_id,
                            evidence_field=candidate.field_id,
                            rank=1,
                            evidence_score=score,
                            categories=categories,
                            evidence_statement=_evidence_statement(
                                candidate.semantic_name, categories, delta
                            ),
                        ),
                    )
                )
            except Exception:
                # A stale, inaccessible, or unresolvable candidate cannot become a factor.
                unusable.append(candidate.semantic_name)

        ranked.sort(key=lambda item: (-item[0], item[1].dimension.casefold()))
        factors = [
            factor.model_copy(update={"rank": index})
            for index, (_, factor) in enumerate(ranked, start=1)
        ]
        limitations = [
            "The factor score is the sum of absolute category contributions from a symmetric "
            "composition and within-category mean decomposition; it is not a causal estimate.",
            "The comparison is descriptive; no uncertainty or statistical significance test is "
            "performed.",
        ]
        if len(discovered_candidates) > len(candidates):
            limitations.append("Candidate examination was capped by the configured maximum.")
        derived = RootCauseDerivedAnalysis(
            method=(
                "Decompose each cohort change into category-composition and within-category "
                "mean contributions; rank dimensions by their total absolute contribution."
            ),
            candidates_examined=len(candidates),
            evidence_queries=evidence_queries,
            factors=factors,
            candidates_without_usable_evidence=list(dict.fromkeys(unusable)),
            limitations=limitations,
        )
        explanation = await self._explainer.explain(observed, derived)
        emphasized_factor = next(
            (factor for factor in factors if factor.rank == explanation.factor_rank),
            None,
        )
        return RootCauseAnalysis(
            observed_data=observed,
            derived_analysis=derived,
            interpretation=_render_interpretation(observed, emphasized_factor),
            recommendation=_render_recommendation(explanation.next_step, emphasized_factor),
        )


class _CandidateDimension(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    entity_id: str
    field_id: str
    semantic_name: str


def discover_candidate_dimensions(
    request: RootCauseRequest, schema: GenericSchemaContext
) -> list[_CandidateDimension]:
    """Select categorical fields from metadata, using discovered relationships as graph context."""
    excluded = {request.metric.casefold()}
    for cohort in (request.baseline, request.current):
        for item in cohort.filters:
            excluded.add(item.attribute.casefold())
    graph: dict[str, set[str]] = {}
    for relationship in schema.relationships:
        left = next(
            (
                relationship.get(key)
                for key in ("table_id", "source_entity", "from_entity", "source_table")
                if isinstance(relationship.get(key), str)
            ),
            None,
        )
        right = next(
            (
                relationship.get(key)
                for key in ("referred_table", "target_entity", "to_entity", "target_table")
                if isinstance(relationship.get(key), str)
            ),
            None,
        )
        if left and right:
            graph.setdefault(left, set()).add(right)
            graph.setdefault(right, set()).add(left)
    metric_entities = {
        str(field.get("entity_id", ""))
        for field in schema.fields
        if request.metric.casefold()
        in {
            str(field.get(key, "")).casefold()
            for key in ("id", "name", "semantic_name", "label", "display_name")
        }
    }
    reachable = set(metric_entities)
    frontier = list(metric_entities)
    while frontier:
        entity = frontier.pop()
        for neighbor in graph.get(entity, set()) - reachable:
            reachable.add(neighbor)
            frontier.append(neighbor)
    candidates: list[_CandidateDimension] = []
    seen: set[tuple[str, str]] = set()
    for field in schema.fields:
        entity_id = str(field.get("entity_id", ""))
        field_id = str(field.get("id", field.get("name", "")))
        if not entity_id or not field_id or (entity_id, field_id) in seen:
            continue
        semantic_name = _semantic_name(field, field_id)
        aliases = {field_id.casefold(), semantic_name.casefold()}
        for key in ("semantic_name", "semantic_type", "label", "display_name", "name"):
            value = field.get(key)
            if isinstance(value, str):
                aliases.add(value.casefold())
        if aliases & excluded or not _is_dimension(field):
            continue
        if metric_entities and entity_id not in reachable:
            continue
        candidates.append(
            _CandidateDimension(entity_id=entity_id, field_id=field_id, semantic_name=semantic_name)
        )
        seen.add((entity_id, field_id))
    return candidates


def _semantic_name(field: Mapping[str, Any], fallback: str) -> str:
    for key in ("semantic_name", "label", "display_name", "description", "name"):
        value = field.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


def _is_dimension(field: Mapping[str, Any]) -> bool:
    semantic_type = str(field.get("semantic_type", field.get("role", ""))).casefold()
    if field.get("is_identifier") is True or semantic_type in {
        "identifier",
        "measure",
        "metric",
        "quantitative",
        "temporal",
        "date",
        "time",
    }:
        return False
    declared = str(field.get("data_type", field.get("type", ""))).casefold()
    if any(
        token in declared
        for token in ("char", "text", "string", "varchar", "enum", "bool", "boolean")
    ):
        return True
    return semantic_type in {"nominal", "categorical", "category", "ordinal", "dimension"}


def _aggregate_number(analysis: AnalyticsResult) -> float | None:
    result = analysis.result
    measure_field = analysis.visualization.encodings.get("y")
    if measure_field and result.rows:
        values = [row.get(measure_field.field) for row in result.rows]
    else:
        values = [value for row in result.rows for value in row.values()]
    numbers = [_as_finite_number(value) for value in values]
    observed = [value for value in numbers if value is not None]
    if not observed:
        return None
    return sum(observed) / len(observed)


def _breakdown(analysis: AnalyticsResult) -> dict[str, float]:
    result = analysis.result
    dimension = analysis.visualization.encodings.get("x")
    measure = analysis.visualization.encodings.get("y")
    if dimension and measure:
        dimension_field, measure_field = dimension.field, measure.field
    else:
        fields = [
            str(column.get("id", column.get("name", "")))
            if isinstance(column, Mapping)
            else str(column)
            for column in result.columns
        ]
        numeric_fields = [
            field
            for field in fields
            if any(_as_finite_number(row.get(field)) is not None for row in result.rows)
        ]
        dimension_fields = [field for field in fields if field not in numeric_fields]
        if not numeric_fields or not dimension_fields:
            return {}
        dimension_field, measure_field = dimension_fields[0], numeric_fields[0]
    grouped: dict[str, list[float]] = {}
    for row in result.rows:
        value = _as_finite_number(row.get(measure_field))
        category = row.get(dimension_field)
        if value is not None and category is not None:
            grouped.setdefault(str(category), []).append(value)
    return {key: sum(values) / len(values) for key, values in grouped.items()}


def _as_finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _evidence_statement(
    dimension: str, categories: list[CategoryEvidence], overall_change: float
) -> str:
    values = "; ".join(
        f"{item.category}: {item.baseline_value:g} to {item.current_value:g} "
        f"(counts {item.baseline_count:g} to {item.current_count:g}; "
        f"shares {item.baseline_share:.1%} to {item.current_share:.1%}; "
        f"composition contribution {item.composition_contribution:+g}; "
        f"within-category contribution {item.within_group_contribution:+g})"
        for item in categories
    )
    return (
        f"By {dimension}, observed category aggregates and decomposed contributions are: "
        f"{values}. "
        f"The overall metric change was {overall_change:+g}."
    )


def _render_interpretation(observed: MetricChangeEvidence, factor: CandidateFactor | None) -> str:
    direction = (
        "increased"
        if observed.absolute_change > 0
        else ("decreased" if observed.absolute_change < 0 else "did not change")
    )
    statement = (
        f"{observed.metric} {direction} from {observed.baseline_value:g} in "
        f"{observed.baseline_label} to {observed.current_value:g} in "
        f"{observed.current_label} (change {observed.absolute_change:+g})."
    )
    if factor is None:
        return statement + " No candidate dimension had usable comparative evidence."
    return (
        statement
        + f" The strongest measured association is with {factor.dimension}: "
        + factor.evidence_statement
        + " This evidence does not establish causation."
    )


def _render_recommendation(next_step: str, factor: CandidateFactor | None) -> str:
    focus = f" for {factor.dimension}" if factor is not None else ""
    actions = {
        "validate_in_new_cohort": (
            f"Validate the observed association{focus} in a separate comparable cohort."
        ),
        "collect_more_observations": (
            f"Collect more comparable observations{focus} before drawing conclusions."
        ),
        "design_controlled_test": (
            f"Design a controlled test{focus} to assess whether the association is causal."
        ),
    }
    return actions[next_step]
