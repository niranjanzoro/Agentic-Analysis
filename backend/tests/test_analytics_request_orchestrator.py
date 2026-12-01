from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.agents.analytics_request_orchestrator import AnalyticsRequestOrchestrator
from app.agents.conversation_context import ConversationContextAgent
from app.agents.conversational_analytics import ConversationalAnalyticsEngine
from app.agents.dashboard_composition import DashboardComposer
from app.agents.intent import IntentAgent
from app.agents.query_pipeline import AnalyticsQueryPipeline
from app.agents.root_cause_analysis import RootCauseAnalysisEngine, RootCauseExplainer
from app.agents.schema_discovery import SchemaDiscoveryAgent
from app.agents.sql_generation import SQLGenerationAgent
from app.agents.sql_validation import SQLValidationAgent
from app.api.routes import router
from app.contracts.security import Policy, User
from app.dependencies import get_authorization_service, get_current_user, get_user_request_service
from app.providers.memory import InMemoryPersistenceProvider
from app.providers.speech import DisabledSpeechToTextProvider, DisabledTextToSpeechProvider
from app.security import PolicyAuthorizationService
from app.services.query_execution import QueryExecutionService
from app.services.voice import UserRequestService


class SQLiteMCPFixture:
    """Unrelated in-memory relational source implementing the MCP catalog contract."""

    def __init__(self, schemas: Mapping[str, Mapping[str, Any]]) -> None:
        self.schemas = dict(schemas)
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        self.queries: list[str] = []
        with self.engine.begin() as connection:
            for app_schema in self.schemas.values():
                for entity in app_schema["entities"]:
                    declarations = ", ".join(
                        f'"{field["id"]}" {field["sql_type"]}'
                        for field in entity["fields"]
                    )
                    connection.execute(text(f'CREATE TABLE "{entity["id"]}" ({declarations})'))
                    for row in entity.get("rows", []):
                        columns = list(row)
                        params = {f"p{index}": row[column] for index, column in enumerate(columns)}
                        names = ", ".join(f'"{name}"' for name in columns)
                        binds = ", ".join(f":p{index}" for index in range(len(columns)))
                        connection.execute(
                            text(f'INSERT INTO "{entity["id"]}" ({names}) VALUES ({binds})'),
                            params,
                        )

    async def applications(self) -> Mapping[str, Any]:
        return {
            "applications": [
                {"id": app_id, "kind": "database", "query_dialect": "sqlite"}
                for app_id in self.schemas
            ]
        }

    async def capabilities(self, application_id: str) -> Mapping[str, Any]:
        return {"capabilities": [{"tool": name} for name in (
            "list_capabilities", "discover_schema", "get_table_metadata",
            "get_column_metadata", "get_relationship_metadata", "execute_query",
        )]}

    async def schema(self, application_id: str) -> Mapping[str, Any]:
        return {"objects": [{"id": entity["id"], "kind": "table"} for entity in self.schemas[application_id]["entities"]]}

    async def table(self, application_id: str, table_id: str) -> Mapping[str, Any]:
        entity = self._entity(application_id, table_id)
        return {"table": {"id": table_id, "columns": entity["fields"]}}

    async def columns(self, application_id: str, table_id: str) -> Mapping[str, Any]:
        return {"columns": self._entity(application_id, table_id)["fields"]}

    async def relationships(self, application_id: str, table_id: str | None = None) -> Mapping[str, Any]:
        return {"relationships": self.schemas[application_id].get("relationships", [])}

    async def query(self, application_id: str, statement: str, parameters, limit: int) -> Mapping[str, Any]:
        self.queries.append(statement)
        with self.engine.connect() as connection:
            result = connection.execute(text(statement), dict(parameters or {}))
            columns = [{"id": name} for name in result.keys()]
            rows = [dict(row._mapping) for row in result]
        return {"ok": True, "columns": columns, "rows": rows, "metadata": {"source": application_id}}

    def _entity(self, application_id: str, table_id: str) -> Mapping[str, Any]:
        return next(item for item in self.schemas[application_id]["entities"] if item["id"] == table_id)


class SemanticFixtureModel:
    """Returns semantic contract records from test intent fixtures and runtime metadata."""

    def __init__(self, intents: Mapping[str, Mapping[str, Any]], updates: Sequence[Mapping[str, Any]] = ()) -> None:
        self.intents = dict(intents)
        self.updates = list(updates)

    async def generate(self, messages: Sequence[Mapping[str, str]], *, options: Mapping[str, Any]) -> str:
        prompt = messages[0]["content"]
        raw_json = prompt
        if "<untrusted_data" in raw_json:
            raw_json = raw_json.split("<untrusted_data", 1)[1].split(">\n", 1)[1].rsplit("\n</untrusted_data>", 1)[0]
        else:
            raw_json = prompt[prompt.rfind("\n") + 1 :]
        payload = json.loads(raw_json)
        if prompt.startswith("Convert the user's analytical request"):
            intent = dict(self.intents[payload["message"]])
            intent.setdefault("question", payload["message"])
            intent.setdefault("clarification_needed", False)
            return json.dumps(intent)
        if prompt.startswith("Select the discovered entities"):
            entities = payload["entities"]
            return json.dumps({
                "relevant_entities": [
                    {"entity_id": entity["id"], "reason": "Semantic fields matched the request.",
                     "relevant_field_ids": [field["id"] for field in entity["fields"]]}
                    for entity in entities
                ],
                "relevant_relationships": payload["relationships"],
            })
        if prompt.startswith("Map the semantic intent"):
            return json.dumps(self._plan(payload["intent"], payload["schema_context"]))
        if prompt.startswith("Interpret this turn"):
            message = payload["message"]
            if self.updates:
                return json.dumps(self.updates.pop(0))
            return json.dumps({"operation": "refine", "question": message})
        if prompt.startswith("Use only the supplied observed"):
            return json.dumps({"factor_rank": 1, "next_step": "validate_in_new_cohort"})
        raise AssertionError(f"Unexpected LLM task prompt: {prompt[:80]}")

    @staticmethod
    def _plan(intent: Mapping[str, Any], schema: Mapping[str, Any]) -> Mapping[str, Any]:
        fields = schema["fields"]
        def match(label: str) -> Mapping[str, Any]:
            return next(
                field for field in fields
                if str(field.get("semantic_name", field["id"])).casefold() == label.casefold()
            )
        metric = intent.get("metric")
        metric_field = match(metric) if metric else None
        dimensions = [match(label) for label in intent.get("dimensions", [])]
        filter_fields = [match(item["attribute"]) for item in intent.get("filters", [])]
        sort_fields = [match(item["attribute"]) for item in intent.get("sort", [])]
        references = [*dimensions, *filter_fields, *sort_fields]
        if metric_field:
            references.append(metric_field)
        base = metric_field or (references[0] if references else fields[0])
        relationships = schema["relationships"] if len({field["entity_id"] for field in references}) > 1 else []
        result: dict[str, Any] = {
            "base_entity_id": base["entity_id"],
            "metric": ({"entity_id": metric_field["entity_id"], "field_id": metric_field["id"]}
                       if metric_field else None),
            "metric_label": metric,
            "dimensions": [{"entity_id": field["entity_id"], "field_id": field["id"]} for field in dimensions],
            "filters": [
                {"field": {"entity_id": field["entity_id"], "field_id": field["id"]},
                 "operator": item["operator"], "value": item.get("value")}
                for field, item in zip(filter_fields, intent.get("filters", []), strict=True)
            ],
            "aggregation": intent.get("aggregation"),
            "relationships": relationships,
            "sort": [
                {"field": {"entity_id": field["entity_id"], "field_id": field["id"]},
                 "direction": item["direction"]}
                for field, item in zip(sort_fields, intent.get("sort", []), strict=True)
            ],
            "time_granularity": (
                "month" if intent.get("time_range") and dimensions and dimensions[0]["semantic_type"] in {"date", "temporal", "timestamp"} else None
            ),
        }
        return result


def _schema(
    app_id: str,
    entity_id: str,
    *,
    temporal: bool = True,
    category: bool = True,
    rows: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    fields = [
        {"id": "observed_value", "semantic_name": "measurement", "type": "DECIMAL", "data_type": "DECIMAL", "semantic_type": "measure", "sql_type": "REAL"},
    ]
    if temporal:
        fields.append({"id": "observed_on", "semantic_name": "observation time", "type": "DATE", "data_type": "DATE", "semantic_type": "temporal", "sql_type": "TEXT"})
    if category:
        fields.append({"id": "group_label", "semantic_name": "group", "type": "VARCHAR", "data_type": "VARCHAR", "semantic_type": "nominal", "sql_type": "TEXT"})
    fields.append({"id": "period_label", "semantic_name": "period", "type": "VARCHAR", "data_type": "VARCHAR", "semantic_type": "nominal", "sql_type": "TEXT"})
    return {
        "entities": [{"id": entity_id, "fields": fields, "rows": list(rows or [
            {"observed_value": 10.0, "observed_on": "2026-01-01", "group_label": "alpha", "period_label": "baseline"},
            {"observed_value": 20.0, "observed_on": "2026-02-01", "group_label": "beta", "period_label": "baseline"},
            {"observed_value": 15.0, "observed_on": "2026-01-03", "group_label": "alpha", "period_label": "current"},
            {"observed_value": 35.0, "observed_on": "2026-02-02", "group_label": "beta", "period_label": "current"},
        ])}],
        "relationships": [],
    }


def _orchestrator(
    model: SemanticFixtureModel,
    catalog: SQLiteMCPFixture,
    *,
    policies: Sequence[Policy] | None = None,
) -> tuple[AnalyticsRequestOrchestrator, PolicyAuthorizationService]:
    authorization = PolicyAuthorizationService(list(policies or [
        Policy.model_validate({
            "policy_id": "test-allow",
            "effect": "allow",
            "subjects": {"all_authenticated": True},
            "actions": ["analytics.*", "data.*", "speech.*"],
            "resource": {},
        })
    ]))
    persistence = InMemoryPersistenceProvider()
    context = ConversationContextAgent(persistence, max_turns=40)
    intent_agent = IntentAgent(model)
    generator = SQLGenerationAgent(model, max_rows=100)
    validator = SQLValidationAgent(generator, authorization, max_rows=100)
    pipeline = AnalyticsQueryPipeline(
        generator,
        validator,
        QueryExecutionService(catalog, timeout_seconds=5, max_rows=100),
    )
    orchestrator = AnalyticsRequestOrchestrator(
        context=context,
        conversations=ConversationalAnalyticsEngine(context, intent_agent, pipeline),
        schema_discovery=SchemaDiscoveryAgent(catalog, model),
        root_cause=RootCauseAnalysisEngine(pipeline, RootCauseExplainer(model), max_rows=100),
        dashboard_composer=DashboardComposer(),
        intent=intent_agent,
    )
    return orchestrator, authorization


def _http_client(orchestrator: AnalyticsRequestOrchestrator, authorization: PolicyAuthorizationService) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    service = UserRequestService(
        orchestrator, DisabledSpeechToTextProvider(), DisabledTextToSpeechProvider(),
        timeout_seconds=10, max_audio_bytes=1000,
    )
    app.dependency_overrides[get_user_request_service] = lambda: service
    app.dependency_overrides[get_authorization_service] = lambda: authorization
    app.dependency_overrides[get_current_user] = lambda: User(user_id="fixture-user")
    return TestClient(app)


def test_api_runs_aggregation_filter_group_rank_time_series_and_dashboard_end_to_end() -> None:
    definitions = {
        "research-source": _schema("research-source", "particle_readings"),
        "field-source": _schema("field-source", "environment_samples"),
        "other-source": _schema("other-source", "unusual_observations"),
    }
    catalog = SQLiteMCPFixture(definitions)
    intents = {
        "Average measurement": {"metric": "measurement", "aggregation": "avg", "dimensions": [], "filters": []},
        "Measurement for alpha": {"metric": "measurement", "aggregation": "avg", "dimensions": [], "filters": [{"attribute": "group", "operator": "eq", "value": "alpha"}]},
        "Measurement by group": {"metric": "measurement", "aggregation": "avg", "dimensions": ["group"], "filters": []},
        "Rank groups by measurement": {"metric": "measurement", "aggregation": "avg", "dimensions": ["group"], "filters": [], "sort": [{"attribute": "measurement", "direction": "desc"}]},
        "Monthly measurement trend": {"metric": "measurement", "aggregation": "avg", "dimensions": ["observation time"], "filters": [], "time_range": "last 12 months"},
        "Unknown synthetic signal": {"metric": "measurement", "aggregation": "avg", "dimensions": [], "filters": []},
    }
    model = SemanticFixtureModel(intents)
    orchestrator, authorization = _orchestrator(model, catalog)
    with _http_client(orchestrator, authorization) as client:
        aggregation = client.post("/requests", json={"text": "Average measurement", "server_id": "test-server", "application_id": "research-source", "conversation_id": "agg"})
        filtered = client.post("/requests", json={"text": "Measurement for alpha", "server_id": "test-server", "application_id": "field-source", "conversation_id": "filter"})
        grouped = client.post("/requests", json={"text": "Measurement by group", "server_id": "test-server", "application_id": "research-source", "conversation_id": "group"})
        ranked = client.post("/requests", json={"text": "Rank groups by measurement", "server_id": "test-server", "application_id": "field-source", "conversation_id": "rank"})
        temporal = client.post("/requests", json={"text": "Monthly measurement trend", "server_id": "test-server", "application_id": "research-source", "conversation_id": "temporal"})
        unknown = client.post("/requests", json={"text": "Unknown synthetic signal", "server_id": "test-server", "application_id": "other-source", "conversation_id": "unknown"})

    responses = [aggregation, filtered, grouped, ranked, temporal, unknown]
    assert all(response.status_code == 200 for response in responses), [
        (response.status_code, response.json().get("detail")) for response in responses
    ]
    assert aggregation.json()["result"]["analysis"]["result"]["rows"]
    assert len(filtered.json()["result"]["analysis"]["result"]["rows"]) == 1
    assert grouped.json()["result"]["analysis"]["visualization"]["mark"] == "bar"
    assert "ORDER BY" in catalog.queries[-3].upper()
    assert "STRFTIME" in catalog.queries[-2].upper()
    dashboard = grouped.json()["result"]["dashboard"]
    assert dashboard["widgets"][0]["visualization"]["encodings"]["x"]["field"] in dashboard["widgets"][0]["field_ids"]
    assert unknown.json()["result"]["application"]["application_id"] == "other-source"


def test_api_runs_four_demonstration_like_and_unrelated_schemas_through_same_pipeline() -> None:
    names = ["crm-like", "erp-like", "hrms-like", "lunar-acoustics"]
    definitions = {name: _schema(name, f"{name.replace('-', '_')}_records") for name in names}
    catalog = SQLiteMCPFixture(definitions)
    model = SemanticFixtureModel({"Show measurement": {"metric": "measurement", "aggregation": "avg", "dimensions": [], "filters": []}})
    orchestrator, authorization = _orchestrator(model, catalog)
    with _http_client(orchestrator, authorization) as client:
        responses = [client.post("/requests", json={"text": "Show measurement", "server_id": "server-a", "application_id": name, "conversation_id": f"case-{index}"}) for index, name in enumerate(names)]
    assert all(response.status_code == 200 for response in responses)
    assert len(catalog.queries) == 4
    assert [response.json()["result"]["application"]["application_id"] for response in responses] == names


def test_crm_erp_hrms_and_unrelated_demo_fixtures_use_the_same_generic_agents() -> None:
    crm = {
        "entities": [{"id": "leads", "fields": [
            {"id": "lead_id", "semantic_name": "lead identifier", "type": "BIGINT", "semantic_type": "identifier", "data_type": "BIGINT", "sql_type": "INTEGER"},
            {"id": "status", "semantic_name": "lead status", "type": "VARCHAR", "semantic_type": "nominal", "data_type": "VARCHAR", "sql_type": "TEXT"},
            {"id": "created_at", "semantic_name": "created time", "type": "DATE", "semantic_type": "temporal", "data_type": "DATE", "sql_type": "TEXT"},
        ], "rows": [
            {"lead_id": 1, "status": "qualified", "created_at": "2026-01-01"},
            {"lead_id": 2, "status": "new", "created_at": "2026-02-01"},
            {"lead_id": 3, "status": "qualified", "created_at": "2026-03-01"},
        ]}], "relationships": [],
    }
    erp = {
        "entities": [
            {"id": "sales_order_lines", "fields": [
                {"id": "order_id", "semantic_name": "order key", "type": "BIGINT", "semantic_type": "identifier", "data_type": "BIGINT", "sql_type": "INTEGER"},
                {"id": "product_id", "semantic_name": "product key", "type": "BIGINT", "semantic_type": "identifier", "data_type": "BIGINT", "sql_type": "INTEGER"},
                {"id": "line_total", "semantic_name": "sales amount", "type": "DECIMAL", "semantic_type": "measure", "data_type": "DECIMAL", "sql_type": "REAL"},
            ], "rows": [
                {"order_id": 1, "product_id": 7, "line_total": 125.0},
                {"order_id": 2, "product_id": 8, "line_total": 210.0},
            ]},
            {"id": "sales_orders", "fields": [
                {"id": "order_id", "semantic_name": "order key", "type": "BIGINT", "semantic_type": "identifier", "data_type": "BIGINT", "sql_type": "INTEGER"},
                {"id": "order_date", "semantic_name": "sales date", "type": "DATE", "semantic_type": "temporal", "data_type": "DATE", "sql_type": "TEXT"},
                {"id": "region", "semantic_name": "sales region", "type": "VARCHAR", "semantic_type": "nominal", "data_type": "VARCHAR", "sql_type": "TEXT"},
            ], "rows": [
                {"order_id": 1, "order_date": "2026-01-12", "region": "north"},
                {"order_id": 2, "order_date": "2026-02-18", "region": "west"},
            ]},
            {"id": "products", "fields": [
                {"id": "product_id", "semantic_name": "product key", "type": "BIGINT", "semantic_type": "identifier", "data_type": "BIGINT", "sql_type": "INTEGER"},
                {"id": "product_name", "semantic_name": "product name", "type": "VARCHAR", "semantic_type": "nominal", "data_type": "VARCHAR", "sql_type": "TEXT"},
            ], "rows": [
                {"product_id": 7, "product_name": "spectrometer"},
                {"product_id": 8, "product_name": "sensor"},
            ]},
        ],
        "relationships": [
            {"table_id": "sales_order_lines", "constrained_columns": ["order_id"], "referred_table": "sales_orders", "referred_columns": ["order_id"]},
            {"table_id": "sales_order_lines", "constrained_columns": ["product_id"], "referred_table": "products", "referred_columns": ["product_id"]},
        ],
    }
    hr = {
        "entities": [
            {"id": "workers", "fields": [
                {"id": "worker_id", "semantic_name": "worker key", "type": "BIGINT", "semantic_type": "identifier", "data_type": "BIGINT", "sql_type": "INTEGER"},
                {"id": "org_unit_id", "semantic_name": "unit key", "type": "BIGINT", "semantic_type": "identifier", "data_type": "BIGINT", "sql_type": "INTEGER"},
                {"id": "annual_compensation", "semantic_name": "employee pay", "type": "DECIMAL", "semantic_type": "measure", "data_type": "DECIMAL", "sql_type": "REAL"},
                {"id": "employment_type", "semantic_name": "employment type", "type": "VARCHAR", "semantic_type": "nominal", "data_type": "VARCHAR", "sql_type": "TEXT"},
            ], "rows": [
                {"worker_id": 1, "org_unit_id": 5, "annual_compensation": 80000.0, "employment_type": "full-time"},
                {"worker_id": 2, "org_unit_id": 6, "annual_compensation": 72000.0, "employment_type": "part-time"},
            ]},
            {"id": "org_units", "fields": [
                {"id": "org_unit_id", "semantic_name": "unit key", "type": "BIGINT", "semantic_type": "identifier", "data_type": "BIGINT", "sql_type": "INTEGER"},
                {"id": "unit_name", "semantic_name": "department", "type": "VARCHAR", "semantic_type": "nominal", "data_type": "VARCHAR", "sql_type": "TEXT"},
            ], "rows": [
                {"org_unit_id": 5, "unit_name": "research"},
                {"org_unit_id": 6, "unit_name": "operations"},
            ]},
        ],
        "relationships": [
            {"table_id": "workers", "constrained_columns": ["org_unit_id"], "referred_table": "org_units", "referred_columns": ["org_unit_id"]},
        ],
    }
    unrelated = _schema("unrelated-source", "sensor_packets")
    schemas = {"demonstration-crm": crm, "demonstration-erp": erp, "demonstration-hrms": hr, "synthetic-field-study": unrelated}
    catalog = SQLiteMCPFixture(schemas)
    intents = {
        "Lead status distribution": {"metric": None, "aggregation": "count", "dimensions": ["lead status"], "filters": []},
        "Monthly sales trend": {"metric": "sales amount", "aggregation": "sum", "dimensions": ["sales date"], "filters": [], "time_range": "last 12 months"},
        "Employee pay by department": {"metric": "employee pay", "aggregation": "avg", "dimensions": ["department"], "filters": []},
        "Unknown field-study measure": {"metric": "measurement", "aggregation": "avg", "dimensions": [], "filters": []},
    }
    model = SemanticFixtureModel(intents)
    orchestrator, authorization = _orchestrator(model, catalog)
    with _http_client(orchestrator, authorization) as client:
        responses = [
            client.post("/requests", json={"text": text_value, "server_id": "configured-server", "application_id": app_id, "conversation_id": f"demo-{index}"})
            for index, (app_id, text_value) in enumerate(zip(schemas, intents, strict=True))
        ]
    assert all(response.status_code == 200 for response in responses), [response.json() for response in responses]
    assert len(catalog.queries) == 4
    assert "FROM \"leads\"" in catalog.queries[0]
    assert "JOIN \"sales_orders\"" in catalog.queries[1]
    assert "JOIN \"org_units\"" in catalog.queries[2]
    assert "sensor_packets" in catalog.queries[3]


def test_conversation_followup_updates_structured_query_state() -> None:
    dataset = _schema("conversation-source", "acoustic_samples")
    catalog = SQLiteMCPFixture({"conversation-source": dataset})
    model = SemanticFixtureModel(
        {"Show measurement": {"metric": "measurement", "aggregation": "avg", "dimensions": [], "filters": []}},
        updates=[{"operation": "refine", "time_range": "last year", "question": "What about last year?"}],
    )
    orchestrator, authorization = _orchestrator(model, catalog)
    with _http_client(orchestrator, authorization) as client:
        first = client.post("/requests", json={"text": "Show measurement", "server_id": "server-a", "application_id": "conversation-source", "conversation_id": "multi-turn"})
        followup = client.post("/requests", json={"text": "What about last year?", "conversation_id": "multi-turn"})
    assert first.status_code == followup.status_code == 200
    assert followup.json()["result"]["conversation"]["query_state"]["time_range"] == "last year"
    assert len(catalog.queries) == 2


def test_dynamic_visualization_root_cause_and_unauthorized_queries() -> None:
    rows = [
        {"observed_value": 10.0, "observed_on": "2025-01-01", "group_label": "alpha", "period_label": "baseline"},
        {"observed_value": 20.0, "observed_on": "2025-02-01", "group_label": "beta", "period_label": "baseline"},
        {"observed_value": 15.0, "observed_on": "2026-01-03", "group_label": "alpha", "period_label": "current"},
        {"observed_value": 35.0, "observed_on": "2026-02-02", "group_label": "beta", "period_label": "current"},
    ]
    catalog = SQLiteMCPFixture({"analysis-source": _schema("analysis-source", "signal_observations", rows=rows)})
    intents = {"Show composition by group": {"metric": "measurement", "aggregation": "sum", "dimensions": ["group"], "filters": []}}
    model = SemanticFixtureModel(intents)
    orchestrator, authorization = _orchestrator(model, catalog)
    with _http_client(orchestrator, authorization) as client:
        composition = client.post("/requests", json={"text": "Show composition by group", "server_id": "server-a", "application_id": "analysis-source"})
        root_cause = client.post("/requests", json={
            "text": "Explain the metric change between cohorts",
            "server_id": "server-a",
            "application_id": "analysis-source",
            "root_cause": {
                "metric": "measurement", "aggregation": "avg", "max_candidates": 3,
                "baseline": {"label": "baseline", "filters": [{"attribute": "period", "operator": "eq", "value": "baseline"}]},
                "current": {"label": "current", "filters": [{"attribute": "period", "operator": "eq", "value": "current"}]},
            },
        })
    assert composition.status_code == root_cause.status_code == 200
    assert composition.json()["result"]["analysis"]["visualization"]["mark"] == "pie"
    assert root_cause.json()["result"]["root_cause"]["derived_analysis"]["factors"]
    assert root_cause.json()["result"]["root_cause"]["causation_established"] is False

    deny_query = Policy.model_validate({
        "policy_id": "deny-query", "effect": "deny", "subjects": {"all_authenticated": True},
        "actions": ["analytics.read_query"], "resource": {"application_id": "analysis-source"},
    })
    submit_request = Policy.model_validate({
        "policy_id": "allow-submit", "effect": "allow", "subjects": {"all_authenticated": True},
        "actions": ["analytics.submit_request"], "resource": {},
    })
    blocked_model = SemanticFixtureModel(intents)
    blocked_orchestrator, blocked_authorization = _orchestrator(blocked_model, catalog, policies=[deny_query, submit_request])
    prior_queries = len(catalog.queries)
    with _http_client(blocked_orchestrator, blocked_authorization) as client:
        denied = client.post("/requests", json={"text": "Show composition by group", "server_id": "server-a", "application_id": "analysis-source"})
    assert denied.status_code == 502
    assert len(catalog.queries) == prior_queries


def test_dangerous_model_output_is_rejected_before_database_execution() -> None:
    catalog = SQLiteMCPFixture({"source": _schema("source", "unknown_measurements")})

    class DangerousModel(SemanticFixtureModel):
        async def generate(self, messages, *, options):
            prompt = messages[0]["content"]
            if prompt.startswith("Map the semantic intent"):
                return json.dumps({"sql": "DROP TABLE unknown_measurements"})
            return await super().generate(messages, options=options)

    model = DangerousModel({"Show measurement": {"metric": "measurement", "aggregation": "avg", "dimensions": [], "filters": []}})
    orchestrator, authorization = _orchestrator(model, catalog)
    with _http_client(orchestrator, authorization) as client:
        result = client.post("/requests", json={"text": "Show measurement", "server_id": "server-a", "application_id": "source"})
    assert result.status_code == 502
    assert catalog.queries == []
