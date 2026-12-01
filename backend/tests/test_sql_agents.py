import asyncio
import copy
import json
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from app.agents.query_pipeline import AnalyticsQueryPipeline
from app.agents.sql_generation import SQLGenerationAgent, SQLGenerationError
from app.agents.sql_validation import SQLValidationAgent, SQLValidationError
from app.contracts.agents import GenericSchemaContext, SemanticIntent
from app.contracts.query_plan import SemanticQueryPlan
from app.services.query_execution import QueryExecutionService


class PlanLanguageModel:
    def __init__(self, responses: Sequence[str]) -> None:
        self._responses = iter(responses)
        self.prompts: list[str] = []

    async def generate(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        options: Mapping[str, Any],
    ) -> str:
        self.prompts.append(messages[0]["content"])
        return next(self._responses)


class Policy:
    def __init__(self, permitted: bool = True) -> None:
        self.permitted = permitted
        self.requests: list[tuple[Mapping[str, Any], str, Mapping[str, Any]]] = []

    async def authorize(
        self,
        principal: Mapping[str, Any],
        action: str,
        resource: Mapping[str, Any],
    ) -> bool:
        self.requests.append((principal, action, resource))
        return self.permitted


class QueryCatalog:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Mapping[str, Any], int]] = []

    async def query(
        self,
        application_id: str,
        statement: str,
        parameters: Mapping[str, Any],
        limit: int,
    ) -> Mapping[str, Any]:
        self.calls.append((application_id, statement, parameters, limit))
        return {"ok": True, "rows": [], "limit": limit}


def _schema(
    application_id: str,
    fact_entity: str,
    dimension_entity: str,
    metric_field: str,
    date_field: str,
    foreign_key: str,
    dimension_key: str,
    dimension_field: str,
) -> tuple[GenericSchemaContext, dict[str, Any]]:
    relationship = {
        "table_id": fact_entity,
        "constrained_columns": [foreign_key],
        "referred_table": dimension_entity,
        "referred_columns": [dimension_key],
    }
    fields = [
        {"entity_id": fact_entity, "id": metric_field, "type": "DECIMAL"},
        {"entity_id": fact_entity, "id": date_field, "type": "DATE"},
        {"entity_id": fact_entity, "id": foreign_key, "type": "INTEGER"},
        {"entity_id": dimension_entity, "id": dimension_key, "type": "INTEGER"},
        {"entity_id": dimension_entity, "id": dimension_field, "type": "VARCHAR"},
    ]
    schema = GenericSchemaContext(
        server_id="discovered-server",
        application_id=application_id,
        query_dialect="mysql",
        capabilities=[{"id": "query.read", "read_only": True}],
        entities=[{"id": fact_entity}, {"id": dimension_entity}],
        fields=fields,
        relationships=[relationship],
        relevant_relationships=[relationship],
        relevant_entities=[],
    )
    plan = {
        "base_entity_id": fact_entity,
        "metric": {"entity_id": fact_entity, "field_id": metric_field},
        "metric_label": "mean observed measure",
        "dimensions": [{"entity_id": dimension_entity, "field_id": dimension_field}],
        "filters": [{
            "field": {"entity_id": fact_entity, "field_id": date_field},
            "operator": "gte",
            "value": "2025-01-01",
        }],
        "aggregation": "avg",
        "relationships": [relationship],
    }
    return schema, plan


def _schemas_and_plans() -> list[tuple[GenericSchemaContext, dict[str, Any]]]:
    # Deliberately dissimilar fixtures: production core sees only runtime metadata.
    return [
        _schema(
            "source-c", "engagement_metrics", "account_profiles", "engagement_value",
            "recorded_on", "profile_ref", "profile_key", "market_segment",
        ),
        _schema(
            "source-e", "stock_events", "storage_bins", "unit_delta",
            "event_date", "bin_ref", "bin_key", "zone_label",
        ),
        _schema(
            "source-h", "attendance_rollups", "work_groups", "hours_logged",
            "work_date", "group_ref", "group_key", "team_label",
        ),
        _schema(
            "source-x", "orbital_observations", "sensor_arrays", "signal_strength",
            "observed_on", "array_ref", "array_key", "array_label",
        ),
    ]


def _policy_and_generator(model: PlanLanguageModel, permitted: bool = True):
    maximum = 7
    generator = SQLGenerationAgent(model, max_rows=maximum)
    policy = Policy(permitted)
    validator = SQLValidationAgent(generator, policy, max_rows=maximum)
    return generator, policy, validator


def test_same_pipeline_generates_and_validates_for_four_runtime_schemas() -> None:
    async def run():
        cases = _schemas_and_plans()
        model = PlanLanguageModel([json.dumps(plan) for _schema, plan in cases])
        generator, policy, validator = _policy_and_generator(model)
        catalog = QueryCatalog()
        execution = QueryExecutionService(catalog, timeout_seconds=1, max_rows=7)
        pipeline = AnalyticsQueryPipeline(generator, validator, execution)
        results = []
        for schema, _plan in cases:
            results.append(await pipeline.execute(
                SemanticIntent(
                    metric="mean observed measure",
                    dimensions=["category"],
                    filters=[{
                        "attribute": "observation date",
                        "operator": "after",
                        "value": "2025-01-01",
                    }],
                    aggregation="average",
                    question="What is the mean observed measure by category since 2025?",
                ),
                schema,
                {"subject": "test-principal"},
                requested_limit=500,
            ))
        return cases, model, policy, catalog, results

    cases, model, policy, catalog, results = asyncio.run(run())
    assert len(results) == 4
    assert len(policy.requests) == 4
    assert len(catalog.calls) == 4
    for (schema, _), (_application, statement, parameters, limit), result in zip(
        cases, catalog.calls, results, strict=True
    ):
        assert _application == schema.application_id
        assert schema.entities[0]["id"] in statement
        assert schema.entities[1]["id"] in statement
        assert "AVG(" in statement
        assert "JOIN" in statement
        assert "LIMIT 7" in statement
        assert "2025-01-01" not in statement
        assert parameters == {"p0": "2025-01-01"}
        assert limit == 7
        assert result.result.rows == []
        assert result.result.metadata["row_count"] == 0
        assert result.result.execution_time_ms >= 0
        assert result.visualization.mark == "table"
    assert policy.requests[0][1] == "analytics.read_query"
    assert policy.requests[0][2]["limit"] == 7
    assert all("required_shape" in prompt for prompt in model.prompts)


def test_query_plan_rejects_an_identifier_not_in_discovered_metadata() -> None:
    schema, plan_value = _schemas_and_plans()[0]
    plan_value = copy.deepcopy(plan_value)
    plan_value["metric"]["field_id"] = "invented_measure"
    model = PlanLanguageModel([json.dumps(plan_value)])
    generator = SQLGenerationAgent(model, max_rows=10)

    async def run() -> None:
        await generator.create_plan(
            SemanticIntent(question="Average measure"), schema
        )

    with pytest.raises(SQLGenerationError, match="invalid for discovered metadata"):
        asyncio.run(run())


def test_model_plan_discards_unrelated_relationships_not_in_runtime_metadata() -> None:
    schema, plan_value = _schemas_and_plans()[0]
    plan_value = copy.deepcopy(plan_value)
    plan_value["relationships"].append({
        "table_id": schema.entities[0]["id"],
        "constrained_columns": ["invented_key"],
        "referred_table": "invented_entity",
        "referred_columns": ["invented_key"],
    })
    generator = SQLGenerationAgent(PlanLanguageModel([json.dumps(plan_value)]), max_rows=10)

    async def run() -> None:
        plan = await generator.create_plan(SemanticIntent(question="Average measure"), schema)
        assert all(item in schema.relationships for item in plan.relationships)

    asyncio.run(run())


def test_query_plan_rejects_an_unsupported_operation() -> None:
    schema, plan_value = _schemas_and_plans()[0]
    plan_value = copy.deepcopy(plan_value)
    plan_value["filters"][0]["operator"] = "execute"
    generator = SQLGenerationAgent(
        PlanLanguageModel([json.dumps(plan_value)]), max_rows=10
    )

    async def run() -> None:
        await generator.create_plan(SemanticIntent(question="Analyze"), schema)

    with pytest.raises(SQLGenerationError, match="invalid for discovered metadata"):
        asyncio.run(run())


def test_sql_generation_requires_runtime_query_dialect_metadata() -> None:
    schema, plan_value = _schemas_and_plans()[0]
    plan = SemanticQueryPlan.model_validate({
        **plan_value,
        "server_id": schema.server_id,
        "application_id": schema.application_id,
    })
    model = PlanLanguageModel([])
    generator = SQLGenerationAgent(model, max_rows=10)
    schema_without_dialect = schema.model_copy(update={"query_dialect": None})

    with pytest.raises(SQLGenerationError, match="does not advertise a SQL query dialect"):
        generator.generate(plan, schema_without_dialect)


def test_query_plan_rejects_undiscovered_relationships_and_type_mismatch() -> None:
    schema, plan_value = _schemas_and_plans()[0]
    plan_value = copy.deepcopy(plan_value)
    plan_value["relationships"][0]["referred_table"] = "invented_entity"
    plan = SemanticQueryPlan.model_validate({
        **plan_value,
        "server_id": schema.server_id,
        "application_id": schema.application_id,
    })
    from app.agents.query_plan_validation import QueryPlanError, validate_semantic_plan

    with pytest.raises(QueryPlanError, match="absent from discovered metadata"):
        validate_semantic_plan(plan, schema)

    schema.fields[0]["type"] = "VARCHAR"
    plan_value["relationships"] = schema.relationships
    plan_value["dimensions"] = [{
        "entity_id": schema.entities[1]["id"],
        "field_id": "market_segment",
    }]
    plan_value["metric"] = {
        "entity_id": schema.entities[0]["id"],
        "field_id": "engagement_value",
    }
    plan = SemanticQueryPlan.model_validate({
        **plan_value,
        "server_id": schema.server_id,
        "application_id": schema.application_id,
    })
    with pytest.raises(QueryPlanError, match="numeric field"):
        validate_semantic_plan(plan, schema)


def test_authorization_denial_prevents_mcp_execution() -> None:
    async def run():
        schema, plan_value = _schemas_and_plans()[0]
        model = PlanLanguageModel([json.dumps(plan_value)])
        generator, policy, validator = _policy_and_generator(model, permitted=False)
        catalog = QueryCatalog()
        execution = QueryExecutionService(catalog, timeout_seconds=1, max_rows=7)
        pipeline = AnalyticsQueryPipeline(generator, validator, execution)
        with pytest.raises(SQLValidationError, match="Authorization policy denied"):
            await pipeline.execute(
                SemanticIntent(question="Mean metric"), schema, {"subject": "blocked"}
            )
        return policy, catalog

    policy, catalog = asyncio.run(run())
    assert len(policy.requests) == 1
    assert catalog.calls == []


def test_sql_validation_rejects_modified_sql_before_mcp() -> None:
    async def run():
        schema, plan_value = _schemas_and_plans()[0]
        model = PlanLanguageModel([json.dumps(plan_value)])
        generator, policy, validator = _policy_and_generator(model)
        plan = await generator.create_plan(SemanticIntent(question="Mean metric"), schema)
        generated = generator.generate(plan, schema, requested_limit=3)
        tampered = generated.model_copy(update={"statement": "DELETE FROM arbitrary_source"})
        with pytest.raises(SQLValidationError, match="do not match the validated semantic plan"):
            await validator.validate(tampered, schema, {"subject": "test"})
        return policy

    policy = asyncio.run(run())
    assert policy.requests == []
