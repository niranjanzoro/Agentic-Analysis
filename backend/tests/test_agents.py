import asyncio
import json
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from app.agents.conversation_context import ConversationContextAgent
from app.agents.intent import IntentAgent, IntentAgentError
from app.agents.schema_discovery import SchemaDiscoveryAgent
from app.contracts.agents import SemanticIntent


class ScriptedLanguageModel:
    def __init__(self, *responses: str) -> None:
        self.responses = list(responses)
        self.messages: list[Sequence[Mapping[str, str]]] = []

    async def generate(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        options: Mapping[str, Any],
    ) -> str:
        self.messages.append(messages)
        return self.responses.pop(0)


class MemoryPersistence:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], Mapping[str, Any]] = {}

    async def save(self, collection: str, key: str, value: Mapping[str, Any]) -> None:
        self.values[(collection, key)] = dict(value)

    async def load(self, collection: str, key: str) -> Mapping[str, Any] | None:
        return self.values.get((collection, key))


class SyntheticCatalog:
    """Exposes an unrelated research schema using the Phase 3 catalog contract."""

    def __init__(self) -> None:
        self.entities = [
            {"id": "aquifer_samples", "description": "Periodic groundwater readings"},
            {"id": "sampling_sites", "description": "Locations for sampling"},
        ]
        self.fields = {
            "aquifer_samples": [
                {"id": "sampled_at", "type": "TIMESTAMP"},
                {"id": "nitrate_mg_l", "type": "DECIMAL"},
                {"id": "site_ref", "type": "INTEGER"},
            ],
            "sampling_sites": [
                {"id": "site_code", "type": "INTEGER"},
                {"id": "watershed_label", "type": "VARCHAR"},
            ],
        }
        self.calls: list[tuple[str, str | None]] = []

    async def applications(self) -> Mapping[str, Any]:
        return {
            "applications": [
                {"id": "watershed-observations", "query_dialect": "mysql"},
                {"id": "regional-forecast-source", "query_dialect": "mysql"},
            ]
        }

    async def capabilities(self, _application_id: str) -> Mapping[str, Any]:
        names = (
            "list_capabilities", "discover_schema", "get_table_metadata",
            "get_column_metadata", "get_relationship_metadata",
        )
        return {"capabilities": [{"tool": name, "id": name} for name in names]}

    async def schema(self, _application_id: str) -> Mapping[str, Any]:
        return {"objects": self.entities}

    async def table(self, _application_id: str, table_id: str) -> Mapping[str, Any]:
        self.calls.append(("table", table_id))
        return {"table": {"id": table_id, "columns": self.fields[table_id]}}

    async def columns(self, _application_id: str, table_id: str) -> Mapping[str, Any]:
        self.calls.append(("columns", table_id))
        return {"columns": self.fields[table_id]}

    async def relationships(
        self, _application_id: str, table_id: str | None = None
    ) -> Mapping[str, Any]:
        self.calls.append(("relationships", table_id))
        return {"relationships": [{
            "table_id": "aquifer_samples",
            "constrained_columns": ["site_ref"],
            "referred_table": "sampling_sites",
            "referred_columns": ["site_code"],
        }]}


def test_intent_agent_returns_semantic_not_physical_mapping() -> None:
    async def run() -> tuple[SemanticIntent, ScriptedLanguageModel]:
        model = ScriptedLanguageModel(json.dumps({
            "metric": "average nitrate concentration",
            "dimensions": ["watershed"],
            "filters": [{"attribute": "sample date", "operator": "after", "value": "2024-01-01"}],
            "time_range": "since 2024-01-01",
            "aggregation": "average",
            "question": "What is the average nitrate concentration by watershed since 2024?",
            "clarification_needed": False,
            "clarification_question": None,
        }))
        intent = await IntentAgent(model).interpret("Average nitrate by watershed since 2024")
        return intent, model

    intent, model = asyncio.run(run())
    assert intent.metric == "average nitrate concentration"
    assert intent.dimensions == ["watershed"]
    prompt = model.messages[0][0]["content"].lower()
    assert "table" in prompt and "do not" in prompt
    assert "aquifer_samples" not in prompt


def test_intent_agent_rejects_invalid_model_contract() -> None:
    async def run() -> None:
        response = ScriptedLanguageModel('{"metric": 3, "unexpected": true}')
        await IntentAgent(response).interpret("Analyze")

    with pytest.raises(IntentAgentError):
        asyncio.run(run())


def test_context_agent_persists_typed_bounded_generic_turns() -> None:
    async def run() -> tuple[Any, MemoryPersistence]:
        persistence = MemoryPersistence()
        principal = {"user_id": "test-user", "tenant_id": "default"}
        agent = ConversationContextAgent(persistence, max_turns=2)
        await agent.record_turn("conversation-x", "first question", principal=principal)
        await agent.record_turn(
            "conversation-x",
            "second question",
            principal=principal,
            server_id="server-a",
            application_id="source-a",
        )
        state = await agent.record_turn(
            "conversation-x", "third question", principal=principal, intent=SemanticIntent(question="third question"),
            pending_clarification="Which period?",
        )
        return state, persistence

    state, persistence = asyncio.run(run())
    assert [turn.user_message for turn in state.turns] == ["second question", "third question"]
    assert state.selected_application_id == "source-a"
    assert state.pending_clarification == "Which period?"
    assert persistence.values[("conversation_context", "conversation-x")]["state_version"] == 1


def test_schema_discovery_uses_synthetic_unknown_application_metadata() -> None:
    async def run():
        model = ScriptedLanguageModel(json.dumps({
            "relevant_entities": [
                {
                    "entity_id": "aquifer_samples",
                    "reason": "Contains measurements and sampling time",
                    "relevant_field_ids": ["nitrate_mg_l", "sampled_at", "invented_field"],
                },
                {
                    "entity_id": "sampling_sites",
                    "reason": "Provides the requested grouping",
                    "relevant_field_ids": ["watershed_label"],
                },
                {
                    "entity_id": "made_up_entity",
                    "reason": "hallucinated",
                    "relevant_field_ids": ["x"],
                },
            ],
            "relevant_relationships": [{
                "table_id": "aquifer_samples",
                "constrained_columns": ["site_ref"],
                "referred_table": "sampling_sites",
                "referred_columns": ["site_code"],
            }, {"table_id": "invented", "referred_table": "not_discovered"}],
        }))
        catalog = SyntheticCatalog()
        intent = SemanticIntent(
            metric="average nitrate concentration",
            dimensions=["watershed"],
            time_range="since 2024",
            aggregation="average",
            question="Average nitrate by watershed?",
        )
        context = await SchemaDiscoveryAgent(catalog, model).discover(
            "research-server", "watershed-observations", intent
        )
        return context, catalog, model

    context, catalog, model = asyncio.run(run())
    assert context.application_id == "watershed-observations"
    assert {entity["id"] for entity in context.entities} == {"aquifer_samples", "sampling_sites"}
    assert {field["id"] for field in context.fields} == {
        "sampled_at", "nitrate_mg_l", "site_ref", "site_code", "watershed_label"
    }
    assert context.relationships[0]["referred_table"] == "sampling_sites"
    assert context.relevant_relationships == context.relationships
    assert [(item.entity_id, item.relevant_field_ids) for item in context.relevant_entities] == [
        ("aquifer_samples", ["nitrate_mg_l", "sampled_at"]),
        ("sampling_sites", ["watershed_label"]),
    ]
    assert len(catalog.calls) == 5
    assert "nitrate_mg_l" in model.messages[0][0]["content"]


def test_schema_discovery_reuses_same_agent_for_a_second_unrelated_schema() -> None:
    class ClimateCatalog(SyntheticCatalog):
        def __init__(self) -> None:
            super().__init__()
            self.entities = [{"id": "storm_tracks"}, {"id": "forecast_windows"}]
            self.fields = {
                "storm_tracks": [
                    {"id": "track_started", "type": "TIMESTAMP"},
                    {"id": "wind_velocity", "type": "FLOAT"},
                ],
                "forecast_windows": [{"id": "window_label", "type": "VARCHAR"}],
            }

        async def relationships(
            self, _application_id: str, table_id: str | None = None
        ) -> Mapping[str, Any]:
            return {"relationships": []}

    async def run():
        model = ScriptedLanguageModel(json.dumps({
            "relevant_entities": [{
                "entity_id": "storm_tracks",
                "reason": "Contains the observed velocity metric",
                "relevant_field_ids": ["wind_velocity", "track_started"],
            }]
        }))
        return await SchemaDiscoveryAgent(ClimateCatalog(), model).discover(
            "climate-server",
            "regional-forecast-source",
            SemanticIntent(
                metric="wind velocity",
                time_range="last month",
                question="Average wind velocity last month",
            ),
        )

    context = asyncio.run(run())
    assert {entity["id"] for entity in context.entities} == {"storm_tracks", "forecast_windows"}
    assert {field["id"] for field in context.fields} == {
        "track_started", "wind_velocity", "window_label"
    }
    assert context.relationships == []
    assert context.relevant_relationships == []
    assert [(item.entity_id, item.relevant_field_ids) for item in context.relevant_entities] == [
        ("storm_tracks", ["wind_velocity", "track_started"])
    ]


def test_schema_discovery_does_not_require_sql_for_metadata_only_sources() -> None:
    class MetadataOnlyCatalog(SyntheticCatalog):
        async def applications(self) -> Mapping[str, Any]:
            return {"applications": [{"id": "watershed-observations"}]}

    async def run():
        model = ScriptedLanguageModel(json.dumps({"relevant_entities": []}))
        return await SchemaDiscoveryAgent(MetadataOnlyCatalog(), model).discover(
            "research-server",
            "watershed-observations",
            SemanticIntent(question="Describe available measurements"),
        )

    context = asyncio.run(run())
    assert context.query_dialect is None


def test_schema_discovery_fails_if_required_metadata_capability_is_missing() -> None:
    class IncompleteCatalog(SyntheticCatalog):
        async def capabilities(self, _application_id: str) -> Mapping[str, Any]:
            return {"capabilities": [{"tool": "discover_schema"}]}

    async def run() -> None:
        await SchemaDiscoveryAgent(
            IncompleteCatalog(), ScriptedLanguageModel("{}")
        ).discover("server", "source", SemanticIntent(question="Analyze"))

    from app.agents.schema_discovery import SchemaDiscoveryError

    with pytest.raises(SchemaDiscoveryError, match="required metadata capabilities"):
        asyncio.run(run())
