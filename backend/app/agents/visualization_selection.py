from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.contracts.agents import GenericSchemaContext, SemanticIntent
from app.contracts.query_plan import SemanticQueryPlan
from app.contracts.query_result import QueryResult
from app.contracts.visualization import (
    VisualizationAlternative,
    VisualizationDataType,
    VisualizationEncoding,
    VisualizationMark,
    VisualizationSpec,
    VisualizationTask,
)


class VisualizationSelector:
    """Select a renderer-neutral view from runtime result structure and metadata."""

    def __init__(self, *, max_categories: int = 30) -> None:
        if max_categories < 1:
            raise ValueError("max_categories must be positive")
        self._max_categories = max_categories

    def select(
        self,
        result: QueryResult,
        intent: SemanticIntent,
        *,
        plan: SemanticQueryPlan | None = None,
        schema: GenericSchemaContext | None = None,
    ) -> VisualizationSpec:
        columns = _runtime_column_metadata(result)
        planned = _planned_field_metadata(plan, schema, len(columns))
        fields: list[dict[str, Any]] = []
        for index, column in enumerate(columns):
            field_id = _column_id(column)
            if field_id is None:
                continue
            metadata = dict(column)
            planned_metadata = dict(planned[index])
            planned_metadata.pop("id", None)
            planned_metadata.pop("name", None)
            planned_metadata.pop("entity_id", None)
            metadata.update(planned_metadata)
            values = [row.get(field_id) for row in result.rows if field_id in row]
            fields.append(
                {
                    "field": field_id,
                    "title": _field_title(metadata, field_id),
                    "data_type": _data_type(metadata, values),
                    "cardinality": _cardinality(
                        field_id, metadata, result.metadata, values
                    ),
                    "role": metadata.get("role"),
                }
            )

        measures = [
            field
            for field in fields
            if field["role"] == "measure" or field["data_type"] == "quantitative"
        ]
        dimensions = [field for field in fields if field not in measures]
        temporal = [field for field in dimensions if field["data_type"] == "temporal"]
        categorical = [
            field
            for field in dimensions
            if field["data_type"] in {"nominal", "ordinal"}
        ]
        quantitative_dimensions = [
            field for field in dimensions if field["data_type"] == "quantitative"
        ]
        aggregation = (
            plan.aggregation
            if plan is not None and plan.aggregation
            else intent.aggregation
        )
        mark: VisualizationMark = "table"
        task: VisualizationTask = "detail"
        encodings: dict[str, VisualizationEncoding] = {}
        rationale = "The result structure does not safely support a more specific chart."

        if not result.rows:
            task = "empty"
            rationale = "The runtime result contains no rows, so a chart would be misleading."
        elif (
            measures
            and not dimensions
            and len(result.rows) == 1
            and aggregation is not None
        ):
            measure = measures[0]
            mark, task = "number", "kpi"
            encodings["y"] = _encoding(measure)
            rationale = "A single numeric aggregate is best presented as a key value."
        elif measures and temporal:
            dimension, measure = temporal[0], measures[0]
            mark, task = "line", "trend"
            encodings = {"x": _encoding(dimension), "y": _encoding(measure)}
            if len(dimensions) > 1:
                encodings["color"] = _encoding(dimensions[1])
            rationale = (
                "A runtime temporal dimension and numeric measure support a time-series view."
            )
        elif measures and quantitative_dimensions:
            dimension, measure = quantitative_dimensions[0], measures[0]
            mark, task = "scatter", "relationship"
            encodings = {"x": _encoding(dimension), "y": _encoding(measure)}
            rationale = "Two runtime quantitative fields support a relationship view."
        elif measures and categorical:
            dimension, measure = categorical[0], measures[0]
            if dimension["cardinality"] <= self._max_categories:
                encodings = {"x": _encoding(dimension), "y": _encoding(measure)}
                if len(categorical) > 1:
                    encodings["color"] = _encoding(categorical[1])
                values = [
                    _finite_number(row.get(measure["field"])) for row in result.rows
                ]
                pie_intent = any(
                    token in intent.question.casefold()
                    for token in ("share", "proportion", "composition", "distribution", "donut", "pie")
                )
                if pie_intent and values and all(value is not None and value >= 0 for value in values):
                    mark = "donut" if "donut" in intent.question.casefold() else "pie"
                    task = "composition"
                    rationale = (
                        "A low-cardinality categorical dimension, non-negative numeric measure, "
                        "and composition-oriented intent support a part-to-whole view."
                    )
                else:
                    mark, task = "bar", "comparison"
                    rationale = "A categorical dimension and numeric measure support a comparison view."
            else:
                rationale = (
                    "The categorical dimension has high observed cardinality; "
                    "a table avoids an overcrowded chart."
                )
        elif len(measures) >= 2:
            left, right = measures[:2]
            mark, task = "scatter", "relationship"
            encodings = {"x": _encoding(left), "y": _encoding(right)}
            rationale = "Two runtime numeric measures support a relationship view."
        elif dimensions:
            task = "distribution"
            rationale = (
                "The result has dimensions but no numeric measure, so the generic table "
                "preserves all returned values."
            )

        return VisualizationSpec(
            task=task,
            mark=mark,
            encodings=encodings,
            aggregation=aggregation,
            cardinality={field["field"]: field["cardinality"] for field in fields},
            accessibility_description=_accessibility_description(
                task, mark, encodings, aggregation, len(result.rows)
            ),
            alternatives=_alternatives(mark, task),
            rationale=rationale,
        )


def _runtime_column_metadata(result: QueryResult) -> list[dict[str, Any]]:
    columns = [
        dict(column) if isinstance(column, Mapping) else {"id": column}
        for column in result.columns
    ]
    if not columns and result.rows:
        columns = [{"id": field_id} for field_id in result.rows[0]]
    supplemental = result.metadata.get(
        "column_metadata", result.metadata.get("columns")
    )
    if isinstance(supplemental, Sequence) and not isinstance(
        supplemental, (str, bytes)
    ):
        by_id = {
            _column_id(item): item
            for item in supplemental
            if isinstance(item, Mapping)
        }
        for column in columns:
            extra = by_id.get(_column_id(column))
            if isinstance(extra, Mapping):
                column.update(extra)
    elif isinstance(supplemental, Mapping):
        for column in columns:
            extra = supplemental.get(_column_id(column))
            if isinstance(extra, Mapping):
                column.update(extra)
    return columns


def _planned_field_metadata(
    plan: SemanticQueryPlan | None,
    schema: GenericSchemaContext | None,
    count: int,
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = [{} for _ in range(count)]
    if plan is None:
        return output
    refs: list[tuple[str, str, str]] = []
    if plan.metric is not None or plan.aggregation == "count":
        refs.append(
            (
                plan.metric.entity_id if plan.metric else "",
                plan.metric.field_id if plan.metric else "",
                "measure",
            )
        )
    refs.extend(
        (item.entity_id, item.field_id, "dimension") for item in plan.dimensions
    )
    if schema is None:
        for index, (_entity, _field, role) in enumerate(refs[:count]):
            output[index]["role"] = role
        return output
    discovered = {
        (
            str(field.get("entity_id", "")),
            str(field.get("id", field.get("name", ""))),
        ): field
        for field in schema.fields
    }
    for index, (entity_id, field_id, role) in enumerate(refs[:count]):
        output[index]["role"] = role
        field = discovered.get((entity_id, field_id))
        if field is not None:
            output[index].update(field)
    if plan.metric_label and output:
        output[0]["label"] = plan.metric_label
    return output


def _column_id(column: Mapping[str, Any] | None) -> str | None:
    if column is None:
        return None
    value = column.get("id", column.get("name", column.get("field")))
    return value if isinstance(value, str) and value else None


def _field_title(metadata: Mapping[str, Any], fallback: str) -> str:
    for key in ("label", "display_name", "title"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return fallback


def _data_type(
    metadata: Mapping[str, Any], values: Sequence[Any]
) -> VisualizationDataType:
    semantic = str(metadata.get("semantic_type", "")).casefold()
    declared = str(metadata.get("data_type", metadata.get("type", ""))).casefold()
    if metadata.get("time_role") or any(
        token in semantic for token in ("time", "date", "temporal")
    ):
        return "temporal"
    if any(token in declared for token in ("date", "time", "timestamp")):
        return "temporal"
    if semantic in {"ordinal", "ordered"}:
        return "ordinal"
    if semantic in {"nominal", "categorical", "category"}:
        return "nominal"
    numeric_tokens = (
        "int",
        "integer",
        "decimal",
        "numeric",
        "number",
        "float",
        "double",
        "real",
        "serial",
    )
    if declared in {"quantitative", "numeric"} or any(
        token in declared for token in numeric_tokens
    ):
        return "quantitative"
    observed = [value for value in values if value is not None]
    if observed and all(
        isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
        for value in observed
    ):
        return "quantitative"
    if observed and all(_is_temporal_value(value) for value in observed):
        return "temporal"
    if observed and all(isinstance(value, str) for value in observed):
        return "nominal"
    return "unknown"


def _is_temporal_value(value: Any) -> bool:
    if isinstance(value, (date, datetime)):
        return True
    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
        return any(character in text for character in ("-", "T", ":"))
    except ValueError:
        return False


def _cardinality(
    field_id: str,
    column: Mapping[str, Any],
    metadata: Mapping[str, Any],
    values: Sequence[Any],
) -> int:
    cardinality = column.get("cardinality")
    if not isinstance(cardinality, int):
        hints = metadata.get("cardinality")
        if isinstance(hints, Mapping):
            cardinality = hints.get(field_id)
    if isinstance(cardinality, int) and cardinality >= 0:
        return cardinality
    return len({_stable(value) for value in values})


def _stable(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return repr(value)


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _encoding(field: Mapping[str, Any]) -> VisualizationEncoding:
    return VisualizationEncoding(
        field=str(field["field"]),
        data_type=field["data_type"],
        title=str(field["title"]),
    )


def _alternatives(
    selected: VisualizationMark, task: VisualizationTask
) -> list[VisualizationAlternative]:
    choices: dict[VisualizationMark, list[VisualizationMark]] = {
        "line": ["bar", "table"],
        "bar": ["table", "line"],
        "number": ["table"],
        "scatter": ["table", "line"],
        "table": ["bar", "line"],
        "pie": ["bar", "table"],
        "donut": ["bar", "table"],
    }
    return [
        VisualizationAlternative(
            mark=mark,
            rationale=f"Alternative generic presentation for the {task} result.",
        )
        for mark in choices[selected]
    ]


def _accessibility_description(
    task: VisualizationTask,
    mark: VisualizationMark,
    encodings: Mapping[str, VisualizationEncoding],
    aggregation: str | None,
    row_count: int,
) -> str:
    if task == "empty":
        return "No data rows were returned."
    if mark == "number":
        measure = encodings.get("y")
        label = measure.title if measure else "Numeric result"
        return f"Single value for {label}; {row_count} result row."
    x, y = encodings.get("x"), encodings.get("y")
    if mark in {"line", "bar", "scatter"} and x and y:
        aggregation_text = f" using {aggregation}" if aggregation else ""
        return (
            f"{mark.title()} view of {y.title} by {x.title}{aggregation_text}; "
            f"{row_count} result rows."
        )
    return f"Table view of {row_count} result rows."
