import asyncio
import json
from collections.abc import Mapping, Sequence
from typing import Any

from app.agents.conversation_context import ConversationContextAgent
from app.agents.conversational_analytics import ConversationalAnalyticsEngine
from app.agents.intent import IntentAgent
from app.contracts.agents import GenericSchemaContext
from app.contracts.query_result import QueryResult
from app.contracts.visualization import AnalyticsResult, VisualizationSpec


class MemoryPersistence:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], Mapping[str, Any]] = {}

    async def save(self, collection: str, key: str, value: Mapping[str, Any]) -> None:
        self.values[(collection, key)] = dict(value)

    async def load(self, collection: str, key: str) -> Mapping[str, Any] | None:
        return self.values.get((collection, key))


class PatchModel:
    async def generate(
        self, messages: Sequence[Mapping[str, str]], *, options: Mapping[str, Any]
    ) -> str:
        prompt = messages[0]["content"]
        raw_json = prompt[prompt.index("{", prompt.index("Return JSON only.")) :]
        if "\n</untrusted_data>" in raw_json:
            raw_json = raw_json.rsplit("\n</untrusted_data>", 1)[0]
        payload = json.loads(raw_json)
        message = payload["message"].lower()
        schema = payload["discovered_schema"]
        metric = next(field["id"] for field in schema["fields"] if field["type"] == "DECIMAL")
        dimension = next(field["id"] for field in schema["fields"] if field["type"] == "VARCHAR")
        if message.startswith("show"):
            patch = {
                "operation": "new_query",
                "metric": metric,
                "aggregation": "avg",
                "question": message,
                "dimensions": [],
                "filters": [],
                "time_range": None,
            }
        elif "last year" in message:
            patch = {"operation": "refine", "time_range": "last year", "question": message}
        elif "break it down" in message:
            patch = {"operation": "refine", "dimensions": [dimension], "question": message}
        else:
            patch = {
                "operation": "refine",
                "filters": [{"attribute": dimension, "operator": "eq", "value": "north"}],
                "question": message,
            }
        return json.dumps(patch)


class CapturingPipeline:
    def __init__(self) -> None:
        self.intents = []

    async def execute(self, intent, schema, principal, *, requested_limit=None):
        self.intents.append(intent)
        return AnalyticsResult(
            result=QueryResult(
                columns=["metric_value"],
                rows=[{"metric_value": 4}],
                metadata={"schema": [field["id"] for field in schema.fields]},
                execution_time_ms=1,
            ),
            visualization=VisualizationSpec(
                task="kpi",
                mark="number",
                encodings={},
                accessibility_description="Single measure",
                rationale="One aggregate",
            ),
        )


def test_refinements_update_structured_state_across_unrelated_schemas() -> None:
    schemas = [
        ("observatory", "radiance", "station"),
        ("volcanology", "ash_density", "volcano"),
        ("linguistics", "phoneme_duration", "dialect"),
        ("botany", "leaf_chlorophyll", "species"),
    ]

    async def run():
        outcomes = []
        for index, (source, measure, group) in enumerate(schemas):
            fields = [
                {"id": measure, "type": "DECIMAL"},
                {"id": "time", "type": "TIMESTAMP"},
                {"id": group, "type": "VARCHAR"},
            ]
            schema = GenericSchemaContext(
                server_id=f"server-{index}",
                application_id=source,
                query_dialect="mysql",
                capabilities=[],
                entities=[{"id": f"{source}_records"}],
                fields=[{"entity_id": f"{source}_records", **field} for field in fields],
                relationships=[],
                relevant_relationships=[],
                relevant_entities=[],
            )
            persistence = MemoryPersistence()
            pipeline = CapturingPipeline()
            engine = ConversationalAnalyticsEngine(
                ConversationContextAgent(persistence, max_turns=10),
                IntentAgent(PatchModel()),
                pipeline,
            )
            principal = {"user_id": "test-user", "tenant_id": "default"}
            first = await engine.turn(f"c-{index}", f"Show {measure}.", schema, principal)
            second = await engine.turn(f"c-{index}", "What about last year?", schema, principal)
            third = await engine.turn(f"c-{index}", "Break it down by category.", schema, principal)
            fourth = await engine.turn(f"c-{index}", "Filter to north.", schema, principal)
            outcomes.append((first, second, third, fourth, pipeline, measure, group))
        return outcomes

    for first, second, third, fourth, pipeline, measure, group in asyncio.run(run()):
        assert first.status == second.status == third.status == fourth.status == "completed"
        state = fourth.state.query_state
        assert state.application in {"observatory", "volcanology", "linguistics", "botany"}
        assert state.metrics == [measure]
        assert state.time_range == "last year"
        assert state.dimensions == [group]
        assert state.filters[0].attribute == group
        assert state.previous_query is not None
        assert state.previous_result is not None
        assert len(pipeline.intents) == 4
        assert pipeline.intents[-1].metric == measure
        assert pipeline.intents[-1].time_range == "last year"
        assert pipeline.intents[-1].dimensions == [group]
        assert pipeline.intents[-1].filters[0].value == "north"


def test_followup_without_a_query_requests_clarification() -> None:
    async def run():
        schema = GenericSchemaContext(
            server_id="s",
            application_id="source",
            query_dialect=None,
            capabilities=[],
            entities=[],
            fields=[],
            relationships=[],
            relevant_relationships=[],
            relevant_entities=[],
        )

        class ClarifyModel:
            async def generate(self, messages, *, options):
                return json.dumps(
                    {
                        "operation": "clarify",
                        "question": "Filter to?",
                        "clarification_question": "What should I filter?",
                    }
                )

        persistence = MemoryPersistence()
        engine = ConversationalAnalyticsEngine(
            ConversationContextAgent(persistence, 4),
            IntentAgent(ClarifyModel()),
            CapturingPipeline(),
        )
        return await engine.turn("new", "Filter to north", schema, {"user_id": "test-user", "tenant_id": "default"})

    response = asyncio.run(run())
    assert response.status == "clarification_required"
    assert response.clarification == "What should I filter?"
    assert not response.state.query_state.metrics
