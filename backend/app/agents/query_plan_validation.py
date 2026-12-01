import json
import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from numbers import Number
from typing import Any

from app.contracts.agents import GenericSchemaContext
from app.contracts.query_plan import FieldReference, SemanticQueryPlan


class QueryPlanError(ValueError):
    pass


FILTER_OPERATORS = {
    "eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "is_null", "is_not_null"
}
AGGREGATIONS = {"count", "sum", "avg", "min", "max"}


def validate_semantic_plan(plan: SemanticQueryPlan, schema: GenericSchemaContext) -> None:
    if plan.server_id != schema.server_id or plan.application_id != schema.application_id:
        raise QueryPlanError("The query plan source does not match the discovered schema scope.")

    entities = {_identifier(value) for value in schema.entities}
    if plan.base_entity_id not in entities:
        raise QueryPlanError("The query plan base entity was not discovered.")

    fields = {
        (str(value.get("entity_id", "")), _identifier(value)): value
        for value in schema.fields
        if _identifier(value)
    }

    used_references = [*plan.dimensions, *(item.field for item in plan.filters)]
    if plan.metric is not None:
        used_references.append(plan.metric)
    for reference in used_references:
        _field_metadata(reference, fields)
    for sorted_item in plan.sort:
        _field_metadata(sorted_item.field, fields)
        if sorted_item.field not in [*plan.dimensions, *([plan.metric] if plan.metric else [])]:
            raise QueryPlanError("Sort fields must be selected by the query plan.")
    if plan.time_granularity is not None:
        temporal_dimensions = [
            item for item in plan.dimensions
            if _type_category(_field_metadata(item, fields)) == "temporal"
        ]
        if not temporal_dimensions:
            raise QueryPlanError("Time bucketing requires a selected temporal dimension.")

    if plan.aggregation not in AGGREGATIONS and plan.aggregation is not None:
        raise QueryPlanError("The query plan uses an unsupported aggregation operation.")
    if plan.metric is None and plan.aggregation not in {"count"}:
        raise QueryPlanError("A metric field or row-count aggregation is required.")
    if plan.aggregation in {"sum", "avg"}:
        category = _type_category(_field_metadata(plan.metric, fields)) if plan.metric else None
        if category != "number":
            raise QueryPlanError("Sum and average require a discovered numeric field.")
    if plan.aggregation in {"min", "max"} and plan.metric:
        category = _type_category(_field_metadata(plan.metric, fields))
        if category not in {"number", "text", "temporal"}:
            raise QueryPlanError("Minimum and maximum require a discovered ordered field type.")

    for item in plan.filters:
        if item.operator not in FILTER_OPERATORS:
            raise QueryPlanError("The query plan uses a disallowed filter operation.")
        metadata = _field_metadata(item.field, fields)
        if item.operator in {"is_null", "is_not_null"} and item.value is not None:
            raise QueryPlanError("Null filters cannot include a comparison value.")
        _validate_filter_type(item.operator, item.value, _type_category(metadata))

    relationship_ids = {
        json.dumps(value, sort_keys=True, default=str) for value in schema.relationships
    }
    for relationship in plan.relationships:
        if json.dumps(relationship, sort_keys=True, default=str) not in relationship_ids:
            raise QueryPlanError(
                "The query plan contains a relationship absent from discovered metadata."
            )
        source, target, _source_fields, _target_fields = _relationship_parts(relationship)
        if source not in entities or target not in entities:
            raise QueryPlanError("A discovered relationship references an unknown entity.")
        _relationship_fields(relationship, fields)

    aliases = _connected_aliases(plan, fields)
    for reference in used_references:
        if reference.entity_id not in aliases:
            raise QueryPlanError(
                "A referenced entity is not connected by discovered relationships."
            )


def _connected_aliases(
    plan: SemanticQueryPlan,
    fields: Mapping[tuple[str, str], Mapping[str, Any]],
) -> dict[str, str]:
    aliases = {plan.base_entity_id: "q0"}
    remaining = list(plan.relationships)
    while remaining:
        progressed = False
        for relationship in list(remaining):
            source = str(relationship["table_id"])
            target = str(relationship["referred_table"])
            if source == target:
                raise QueryPlanError(
                    "Self-referential joins are not supported by this query plan contract."
                )
            source_joined = source in aliases
            target_joined = target in aliases
            if source_joined == target_joined:
                continue
            new_entity = target if source_joined else source
            aliases[new_entity] = f"q{len(aliases)}"
            remaining.remove(relationship)
            progressed = True
        if not progressed:
            raise QueryPlanError("The selected relationships do not form a connected join path.")

    # Every relationship endpoint and key must exist even when the join is only a bridge.
    for relationship in plan.relationships:
        source, target, source_fields, target_fields = _relationship_parts(relationship)
        if source not in aliases or target not in aliases:
            raise QueryPlanError("A selected relationship is outside the discovered query graph.")
        if len(source_fields) != len(target_fields) or not source_fields:
            raise QueryPlanError("Discovered relationship key metadata is incomplete.")
        for field_id in source_fields:
            if (source, field_id) not in fields:
                raise QueryPlanError("A relationship references an undiscovered source field.")
        for field_id in target_fields:
            if (target, field_id) not in fields:
                raise QueryPlanError("A relationship references an undiscovered target field.")
    return aliases


def _field_metadata(
    reference: FieldReference | None,
    fields: Mapping[tuple[str, str], Mapping[str, Any]],
) -> Mapping[str, Any]:
    if reference is None:
        raise QueryPlanError("A required metric field is missing.")
    value = fields.get((reference.entity_id, reference.field_id))
    if value is None:
        raise QueryPlanError("The query plan references a field absent from discovered metadata.")
    if not isinstance(value.get("type"), str) or not value["type"].strip():
        raise QueryPlanError("Discovered field metadata does not include a data type.")
    return value


def _type_category(field: Mapping[str, Any]) -> str:
    semantic_type = field.get("semantic_type")
    semantic = str(semantic_type or "").strip().lower()
    semantic_categories = {
        "number": "number", "numeric": "number", "integer": "number",
        "decimal": "number", "float": "number", "measure": "number",
        "quantity": "number", "ratio": "number", "continuous": "number",
        "categorical": "text", "nominal": "text", "ordinal": "text",
        "label": "text", "textual": "text", "temporal": "temporal",
        "date": "temporal", "datetime": "temporal", "timestamp": "temporal",
    }
    if semantic in semantic_categories:
        return semantic_categories[semantic]
    raw_type = str(field.get("type", field.get("data_type", ""))).strip().lower()
    if not raw_type:
        return "unknown"
    tokens = set(re.findall(r"[a-z]+", raw_type))
    if tokens & {"int", "integer", "smallint", "bigint", "tinyint", "decimal", "numeric", "float", "double", "real", "number"}:
        return "number"
    if tokens & {"date", "datetime", "timestamp", "time"}:
        return "temporal"
    if tokens & {"char", "varchar", "string", "text", "enum"}:
        return "text"
    if tokens & {"bool", "boolean"}:
        return "boolean"
    if tokens & {"binary", "varbinary", "blob"}:
        return "binary"
    if tokens & {"json", "array", "object", "struct"}:
        return "structured"
    return "unknown"


def _validate_filter_type(operator: str, value: Any, category: str) -> None:
    if operator in {"is_null", "is_not_null"}:
        return
    values = value if operator in {"in", "not_in"} else [value]
    if operator in {"in", "not_in"} and (not isinstance(value, list) or not value):
        raise QueryPlanError("Membership filters require a non-empty list value.")
    if operator in {"gt", "gte", "lt", "lte"} and category == "boolean":
        raise QueryPlanError("Ordering comparisons are not valid for boolean fields.")
    if operator in {"gt", "gte", "lt", "lte"} and category == "unknown":
        raise QueryPlanError("The discovered field type does not support ordering validation.")
    if category == "unknown":
        raise QueryPlanError(
            "The discovered field type is not classifiable; value filtering is denied."
        )
    for item in values:
        if item is None:
            raise QueryPlanError("Null comparisons must use an explicit null filter operation.")
        if category == "number" and (
            isinstance(item, bool) or not isinstance(item, (Number, Decimal))
        ):
            raise QueryPlanError("Filter value does not match the discovered numeric field type.")
        if category == "text" and not isinstance(item, str):
            raise QueryPlanError("Filter value does not match the discovered text field type.")
        if category == "temporal" and not isinstance(item, (str, date, datetime)):
            raise QueryPlanError("Filter value does not match the discovered temporal field type.")
        if category == "boolean" and not isinstance(item, bool):
            raise QueryPlanError("Filter value does not match the discovered boolean field type.")
        if category == "binary" and not isinstance(item, (str, bytes)):
            raise QueryPlanError("Filter value does not match the discovered binary field type.")
        if category == "structured" and not isinstance(item, (dict, list)):
            raise QueryPlanError(
                "Filter value does not match the discovered structured field type."
            )


def _relationship_parts(relationship: Mapping[str, Any]) -> tuple[str, str, list[str], list[str]]:
    source = relationship.get("table_id")
    target = relationship.get("referred_table")
    source_fields = relationship.get("constrained_columns")
    target_fields = relationship.get("referred_columns")
    if (
        not isinstance(source, str)
        or not isinstance(target, str)
        or not isinstance(source_fields, list)
        or not isinstance(target_fields, list)
        or not all(isinstance(value, str) for value in [*source_fields, *target_fields])
    ):
        raise QueryPlanError("Relationship metadata does not satisfy the discovered MCP contract.")
    return source, target, source_fields, target_fields


def _relationship_fields(
    relationship: Mapping[str, Any],
    fields: Mapping[tuple[str, str], Mapping[str, Any]],
) -> None:
    source, target, source_fields, target_fields = _relationship_parts(relationship)
    if not source_fields or len(source_fields) != len(target_fields):
        raise QueryPlanError("Discovered relationship key metadata is incomplete.")
    if any((source, item) not in fields for item in source_fields):
        raise QueryPlanError(
            "Relationship metadata refers to a source field absent from discovery."
        )
    if any((target, item) not in fields for item in target_fields):
        raise QueryPlanError(
            "Relationship metadata refers to a target field absent from discovery."
        )
    for source_field, target_field in zip(source_fields, target_fields, strict=True):
        source_type = _type_category(fields[(source, source_field)])
        target_type = _type_category(fields[(target, target_field)])
        if source_type == "unknown" or source_type != target_type:
            raise QueryPlanError(
                "Relationship key field types are missing or incompatible in discovered metadata."
            )


def _identifier(value: Mapping[str, Any]) -> str:
    return str(value.get("id") or value.get("name") or "")
