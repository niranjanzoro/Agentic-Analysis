from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.agents.conversation_context import ConversationContextAgent
from app.agents.intent import IntentAgent
from app.agents.query_pipeline import AnalyticsQueryPipeline
from app.contracts.agents import (
    ConversationIntentUpdate,
    ConversationQueryState,
    ConversationState,
    GenericSchemaContext,
    SemanticIntent,
)
from app.contracts.visualization import AnalyticsResult


class ConversationAnalyticsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["completed", "clarification_required"]
    state: ConversationState
    analysis: AnalyticsResult | None = None
    clarification: str | None = None


class ConversationalAnalyticsEngine:
    """Refines source-neutral query state and runs it through the analytics pipeline."""

    def __init__(
        self,
        context: ConversationContextAgent,
        intent: IntentAgent,
        pipeline: AnalyticsQueryPipeline,
    ) -> None:
        self._context = context
        self._intent = intent
        self._pipeline = pipeline

    async def turn(
        self,
        conversation_id: str,
        message: str,
        schema: GenericSchemaContext,
        principal: Mapping[str, Any],
        *,
        initial_intent: SemanticIntent | None = None,
    ) -> ConversationAnalyticsResponse:
        state = await self._context.load(conversation_id, principal=principal)
        if initial_intent is None:
            patch = await self._intent.interpret_update(
                message,
                query_state=state.query_state.model_dump(mode="json"),
                schema_context=schema.model_dump(mode="json"),
            )
        else:
            patch = ConversationIntentUpdate(
                operation="clarify" if initial_intent.clarification_needed else "new_query",
                metric=initial_intent.metric,
                dimensions=initial_intent.dimensions,
                filters=initial_intent.filters,
                time_range=initial_intent.time_range,
                aggregation=initial_intent.aggregation,
                sort=initial_intent.sort,
                question=initial_intent.question,
                clarification_question=initial_intent.clarification_question,
            )
        if patch.operation == "clarify":
            clarification = (
                patch.clarification_question or "Could you clarify the requested analysis?"
            )
            updated = await self._context.record_turn(
                conversation_id,
                message,
                principal=principal,
                schema_context=schema.model_dump(mode="json"),
                server_id=schema.server_id,
                application_id=schema.application_id,
                pending_clarification=clarification,
            )
            return ConversationAnalyticsResponse(
                status="clarification_required", state=updated, clarification=clarification
            )

        current = state.query_state
        is_new = patch.operation == "new_query"
        base = SemanticIntent(question=patch.question) if is_new else current.as_intent()
        fields = patch.model_fields_set
        metric = patch.metric if is_new or "metric" in fields else base.metric
        dimensions = (
            self._merge_values(
                [] if is_new else base.dimensions, patch.dimensions, append=not is_new
            )
            if is_new or "dimensions" in fields
            else base.dimensions
        )
        filters = (
            self._merge_filters([] if is_new else base.filters, patch.filters, append=not is_new)
            if is_new or "filters" in fields
            else base.filters
        )
        time_range = patch.time_range if is_new or "time_range" in fields else base.time_range
        aggregation = patch.aggregation if is_new or "aggregation" in fields else base.aggregation
        question = patch.question or base.question
        merged_intent = SemanticIntent(
            metric=metric,
            dimensions=dimensions,
            filters=filters,
            time_range=time_range,
            aggregation=aggregation,
            sort=(patch.sort if patch.sort is not None else base.sort)
            if is_new or "sort" in fields
            else base.sort,
            question=question,
        )
        if merged_intent.clarification_needed or not (merged_intent.metric or merged_intent.dimensions):
            clarification = (
                merged_intent.clarification_question or "Which measure should I analyze?"
            )
            updated = await self._context.record_turn(
                conversation_id,
                message,
                principal=principal,
                intent=merged_intent,
                schema_context=schema.model_dump(mode="json"),
                server_id=schema.server_id,
                application_id=schema.application_id,
                pending_clarification=clarification,
            )
            return ConversationAnalyticsResponse(
                status="clarification_required", state=updated, clarification=clarification
            )

        sort = patch.sort if is_new or "sort" in fields else current.sort
        limit = patch.limit if is_new or "limit" in fields else current.limit
        next_state = ConversationQueryState(
            application=schema.application_id,
            data_source=schema.server_id,
            metrics=[metric] if metric else [],
            dimensions=dimensions,
            filters=filters,
            time_range=time_range,
            sort=[item.model_dump(mode="json") if hasattr(item, "model_dump") else item for item in (sort or [])],
            limit=limit,
            previous_query=merged_intent,
            previous_result=current.previous_result,
            dashboard_state=current.dashboard_state,
        )
        analysis = await self._pipeline.execute(
            merged_intent, schema, principal, requested_limit=limit
        )
        next_state = next_state.model_copy(update={"previous_result": analysis})
        updated = await self._context.record_turn(
            conversation_id,
            message,
            principal=principal,
            intent=merged_intent,
            schema_context=schema.model_dump(mode="json"),
            server_id=schema.server_id,
            application_id=schema.application_id,
            pending_clarification=None,
            query_state=next_state,
        )
        return ConversationAnalyticsResponse(status="completed", state=updated, analysis=analysis)

    @staticmethod
    def _merge_values(existing: list[str], updates: list[str] | None, *, append: bool) -> list[str]:
        if updates is None:
            return list(existing)
        values = [*existing, *updates] if append else updates
        return list(dict.fromkeys(value for value in values if value))

    @staticmethod
    def _merge_filters(
        existing: list[Any], updates: list[Any] | None, *, append: bool
    ) -> list[Any]:
        if updates is None:
            return list(existing)
        values = [*existing, *updates] if append else updates
        unique: dict[str, Any] = {}
        for item in values:
            unique[item.model_dump_json()] = item
        return list(unique.values())
