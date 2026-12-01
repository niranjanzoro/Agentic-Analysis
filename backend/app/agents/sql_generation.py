import json
from collections.abc import Mapping
from datetime import date
from typing import Any

import sqlglot
from pydantic import ValidationError
from sqlglot import exp

from app.agents.prompt_safety import UNTRUSTED_DATA_INSTRUCTION, frame_untrusted_data
from app.agents.query_plan_validation import QueryPlanError, validate_semantic_plan
from app.contracts.agents import GenericSchemaContext, SemanticIntent
from app.contracts.query_plan import GeneratedQuery, SemanticQueryPlan
from app.providers.interfaces import LanguageModelProvider


class SQLGenerationError(ValueError):
    pass


class SQLGenerationAgent:
    """Plans from discovered metadata, then compiles SQL without LLM-authored SQL."""

    def __init__(
        self,
        language_model: LanguageModelProvider,
        *,
        max_rows: int,
        model_options: Mapping[str, Any] | None = None,
    ) -> None:
        if max_rows < 1:
            raise ValueError("max_rows must be positive")
        self._language_model = language_model
        self._max_rows = max_rows
        self._model_options = dict(model_options or {})

    async def create_plan(
        self, intent: SemanticIntent, schema: GenericSchemaContext
    ) -> SemanticQueryPlan:
        payload = {
            "reference_date": date.today().isoformat(),
            "intent": intent.model_dump(mode="json"),
            "schema_context": schema.model_dump(mode="json"),
            "required_shape": {
                "base_entity_id": "discovered entity identifier",
                "metric": {
                    "entity_id": "discovered entity identifier",
                    "field_id": "discovered field identifier",
                },
                "metric_label": "semantic label or null",
                "dimensions": [{
                    "entity_id": "discovered entity identifier",
                    "field_id": "discovered field identifier",
                }],
                "filters": [{
                    "field": {
                        "entity_id": "discovered entity identifier",
                        "field_id": "discovered field identifier",
                    },
                    "operator": "eq|ne|gt|gte|lt|lte|in|not_in|is_null|is_not_null",
                    "value": "JSON value",
                }],
                "aggregation": "count|sum|avg|min|max or null",
                "time_granularity": "day|week|month|quarter|year or null; use only for a temporal dimension",
                "sort": [{"field": {"entity_id": "selected entity", "field_id": "selected field"}, "direction": "asc|desc"}],
                "relationships": ["exact relationship objects copied from discovered metadata"],
            },
        }
        prompt = (
            "Map the semantic intent into a semantic query plan using only entity and field "
            "identifiers present in schema_context. Copy every join relationship exactly from "
            "discovered metadata. Do not write SQL or invent identifiers. Select the smallest "
            "connected set of entities that can answer the intent. Translate requested time buckets "
            "to time_granularity and use an appropriate discovered temporal dimension. Translate "
            "ranking requests to sort entries that reference selected fields. Return JSON only. The required "
            "shape is required_shape; do not include server_id or application_id.\n"
            f"{UNTRUSTED_DATA_INSTRUCTION}\n"
            + frame_untrusted_data("planning_context", payload)
        )
        raw = await self._language_model.generate(
            [{"role": "user", "content": prompt}],
            options=self._model_options,
        )
        try:
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError("Plan must be a JSON object.")
            if value.get("aggregation") is not None:
                value["aggregation"] = _canonical_aggregation(value["aggregation"])
            for key in ("dimensions", "filters", "sort", "relationships"):
                if value.get(key) is None:
                    value[key] = []
            if isinstance(value.get("relationships"), list):
                discovered = [
                    json.dumps(item, sort_keys=True, default=str)
                    for item in schema.relationships
                ]
                value["relationships"] = [
                    item for item in value["relationships"]
                    if isinstance(item, Mapping)
                    and json.dumps(item, sort_keys=True, default=str) in discovered
                ]
            if value.get("time_granularity") and not _has_temporal_dimension(
                value.get("dimensions", []), schema
            ):
                value["time_granularity"] = None
            value["server_id"] = schema.server_id
            value["application_id"] = schema.application_id
            plan = SemanticQueryPlan.model_validate(value)
            validate_semantic_plan(plan, schema)
            return plan
        except (ValidationError, ValueError) as error:
            message = "The semantic query plan is invalid for discovered metadata."
            raise SQLGenerationError(message) from error

    def generate(
        self,
        plan: SemanticQueryPlan,
        schema: GenericSchemaContext,
        *,
        requested_limit: int | None = None,
    ) -> GeneratedQuery:
        dialect = schema.query_dialect
        if not dialect:
            raise SQLGenerationError(
                "The selected MCP application does not advertise a SQL query dialect."
            )
        try:
            validate_semantic_plan(plan, schema)
            limit = self._bounded_limit(requested_limit)
            statement, parameters = self._compile(plan, schema, limit)
        except (ValueError, sqlglot.errors.SqlglotError) as error:
            message = "SQL generation failed closed for the semantic query plan."
            raise SQLGenerationError(message) from error
        return GeneratedQuery(
            plan=plan,
            dialect=dialect,
            statement=statement,
            parameters=parameters,
            limit=limit,
        )

    def _bounded_limit(self, requested_limit: int | None) -> int:
        if requested_limit is not None and requested_limit < 1:
            raise QueryPlanError("Query limit must be a positive integer.")
        return min(requested_limit or self._max_rows, self._max_rows)

    def _compile(
        self,
        plan: SemanticQueryPlan,
        schema: GenericSchemaContext,
        limit: int,
    ) -> tuple[str, dict[str, Any]]:
        dialect = schema.query_dialect
        if not dialect:
            raise QueryPlanError(
                "The selected MCP application does not advertise a SQL query dialect."
            )
        aliases = {plan.base_entity_id: "q0"}
        joins, aliases = self._compile_joins(plan, aliases, dialect)
        selections: list[str] = []
        dimensions: list[str] = []
        if plan.metric is not None:
            metric = _column_sql(plan.metric.entity_id, plan.metric.field_id, aliases, dialect)
            expression = f"{plan.aggregation.upper()}({metric})" if plan.aggregation else metric
            selections.append(f"{expression} AS {_quote('metric_value', dialect)}")
        elif plan.aggregation == "count":
            selections.append(f"COUNT(*) AS {_quote('metric_value', dialect)}")
        temporal_dimension = next(
            (
                reference
                for reference in plan.dimensions
                if plan.time_granularity
                and _field_is_temporal(reference, schema)
            ),
            None,
        )
        for index, reference in enumerate(plan.dimensions, start=1):
            column = _column_sql(reference.entity_id, reference.field_id, aliases, dialect)
            if temporal_dimension == reference and plan.time_granularity:
                column = _time_bucket(column, plan.time_granularity, dialect)
            dimensions.append(column)
            selections.append(
                f"{column} AS {_quote(f'dimension_{index}', dialect)}"
            )
        if not selections:
            raise QueryPlanError("The query plan does not select a metric or dimension.")

        parameters: dict[str, Any] = {}
        predicates = [
            _filter_sql(item, aliases, dialect, parameters)
            for item in plan.filters
        ]
        statement = (
            "SELECT " + ", ".join(selections)
            + " FROM " + _quote(plan.base_entity_id, dialect)
            + " AS " + _quote(aliases[plan.base_entity_id], dialect)
            + " " + " ".join(joins)
        ).strip()
        if predicates:
            statement += " WHERE " + " AND ".join(f"({value})" for value in predicates)
        if plan.aggregation and dimensions:
            statement += " GROUP BY " + ", ".join(dimensions)
        if plan.sort:
            aliases_by_field: dict[tuple[str, str], str] = {}
            if plan.metric is not None:
                aliases_by_field[(plan.metric.entity_id, plan.metric.field_id)] = "metric_value"
            aliases_by_field.update(
                {
                    (reference.entity_id, reference.field_id): f"dimension_{index}"
                    for index, reference in enumerate(plan.dimensions, start=1)
                }
            )
            order_parts = []
            for item in plan.sort:
                output_alias = aliases_by_field.get((item.field.entity_id, item.field.field_id))
                if output_alias is None:
                    raise QueryPlanError("Sort fields must be selected by the semantic query plan.")
                order_parts.append(f"{_quote(output_alias, dialect)} {item.direction.upper()}")
            statement += " ORDER BY " + ", ".join(order_parts)
        limit_sql = exp.Limit(
            expression=exp.Literal.number(limit)
        ).sql(dialect=dialect)
        statement += " " + limit_sql
        return statement, parameters

    def _compile_joins(
        self,
        plan: SemanticQueryPlan,
        aliases: dict[str, str],
        dialect: str,
    ) -> tuple[list[str], dict[str, str]]:
        rendered: list[str] = []
        remaining = list(plan.relationships)
        while remaining:
            progressed = False
            for relationship in list(remaining):
                source, target, source_fields, target_fields = _relationship_parts(relationship)
                source_joined, target_joined = source in aliases, target in aliases
                if source_joined == target_joined:
                    continue
                next_entity = target if source_joined else source
                aliases[next_entity] = f"q{len(aliases)}"
                if source_joined:
                    left_entity, left_fields = source, source_fields
                    right_entity, right_fields = target, target_fields
                else:
                    left_entity, left_fields = target, target_fields
                    right_entity, right_fields = source, source_fields
                comparisons = [
                    f"{_column_sql(left_entity, left_field, aliases, dialect)} = "
                    f"{_column_sql(right_entity, right_field, aliases, dialect)}"
                    for left_field, right_field in zip(left_fields, right_fields, strict=True)
                ]
                rendered.append(
                    "JOIN " + _quote(next_entity, dialect) + " AS "
                    + _quote(aliases[next_entity], dialect)
                    + " ON " + " AND ".join(comparisons)
                )
                remaining.remove(relationship)
                progressed = True
            if not progressed:
                raise QueryPlanError(
                    "The selected relationships do not form a connected join path."
                )
        return rendered, aliases


def _quote(identifier: str, dialect: str) -> str:
    return exp.to_identifier(identifier, quoted=True).sql(dialect=dialect)


def _field_is_temporal(reference: Any, schema: GenericSchemaContext) -> bool:
    field = next(
        (
            item for item in schema.fields
            if str(item.get("entity_id", "")) == reference.entity_id
            and str(item.get("id", item.get("name", ""))) == reference.field_id
        ),
        {},
    )
    declared = str(field.get("data_type", field.get("type", ""))).casefold()
    semantic = str(field.get("semantic_type", "")).casefold()
    return any(token in declared for token in ("date", "time")) or any(
        token in semantic for token in ("date", "time", "temporal")
    )


def _time_bucket(column_sql: str, granularity: str, dialect: str) -> str:
    expression: exp.Expression
    if dialect.casefold() == "sqlite":
        formats = {
            "day": "%Y-%m-%d",
            "week": "%Y-%W",
            "month": "%Y-%m",
            "quarter": "%Y-%m",
            "year": "%Y",
        }
        if granularity == "quarter":
            date_value = sqlglot.parse_one(column_sql, read=dialect)
            year_value = exp.Anonymous(this="strftime", expressions=[exp.Literal.string("%Y"), date_value.copy()])
            month_value = exp.Anonymous(this="strftime", expressions=[exp.Literal.string("%m"), date_value.copy()])
            quarter_value = exp.Cast(this=exp.Div(this=exp.Add(this=exp.Cast(this=month_value, to=exp.DataType.build("INT")), expression=exp.Literal.number(2)), expression=exp.Literal.number(3)), to=exp.DataType.build("INT"))
            return exp.Concat(expressions=[year_value, exp.Literal.string("-Q"), quarter_value]).sql(dialect=dialect)
        expression = exp.Anonymous(
            this="strftime",
            expressions=[exp.Literal.string(formats[granularity]), sqlglot.parse_one(column_sql, read=dialect)],
        )
        return expression.sql(dialect=dialect)
    expression = exp.DateTrunc(  # type: ignore[no-untyped-call]
        unit=exp.Var(this=granularity.upper()),
        this=sqlglot.parse_one(column_sql, read=dialect),
    )
    return expression.sql(dialect=dialect)


def _column_sql(entity_id: str, field_id: str, aliases: Mapping[str, str], dialect: str) -> str:
    alias = aliases.get(entity_id)
    if alias is None:
        raise QueryPlanError("A selected field entity is not part of the query graph.")
    return f"{_quote(alias, dialect)}.{_quote(field_id, dialect)}"


def _filter_sql(
    item: Any,
    aliases: Mapping[str, str],
    dialect: str,
    parameters: dict[str, Any],
) -> str:
    column = _column_sql(item.field.entity_id, item.field.field_id, aliases, dialect)
    if item.operator == "is_null":
        return f"{column} IS NULL"
    if item.operator == "is_not_null":
        return f"{column} IS NOT NULL"
    operators = {"eq": "=", "ne": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
    if item.operator in operators:
        name = f"p{len(parameters)}"
        parameters[name] = item.value
        return f"{column} {operators[item.operator]} :{name}"
    if item.operator in {"in", "not_in"}:
        name_list = []
        for value in item.value:
            name = f"p{len(parameters)}"
            parameters[name] = value
            name_list.append(f":{name}")
        keyword = "NOT IN" if item.operator == "not_in" else "IN"
        return f"{column} {keyword} ({', '.join(name_list)})"
    raise QueryPlanError("The query plan uses a disallowed filter operation.")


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
    ):
        raise QueryPlanError("Relationship metadata does not satisfy the discovered MCP contract.")
    return source, target, source_fields, target_fields


def _canonical_aggregation(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    normalized = value.strip().casefold().replace("_", " ")
    synonyms = {
        "average": "avg",
        "mean": "avg",
        "arithmetic mean": "avg",
        "total": "sum",
        "minimum": "min",
        "maximum": "max",
        "row count": "count",
        "number of rows": "count",
    }
    return synonyms.get(normalized, normalized)


def _has_temporal_dimension(
    dimensions: Any, schema: GenericSchemaContext
) -> bool:
    if not isinstance(dimensions, list):
        return False
    references = {
        (item.get("entity_id"), item.get("field_id"))
        for item in dimensions
        if isinstance(item, Mapping)
    }
    for field in schema.fields:
        if (field.get("entity_id"), field.get("id")) not in references:
            continue
        semantic_type = str(field.get("semantic_type", "")).casefold()
        data_type = str(field.get("type", field.get("data_type", ""))).casefold()
        if semantic_type in {"date", "datetime", "temporal", "timestamp"} or any(
            marker in data_type for marker in ("date", "time")
        ):
            return True
    return False
