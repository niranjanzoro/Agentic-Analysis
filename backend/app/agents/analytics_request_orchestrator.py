from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal
from uuid import uuid4

from app.agents.conversation_context import ConversationContextAgent
from app.agents.conversational_analytics import ConversationalAnalyticsEngine
from app.agents.dashboard_composition import DashboardComposer
from app.agents.intent import IntentAgent
from app.agents.result_interpretation import interpret_analysis_result
from app.agents.root_cause_analysis import RootCauseAnalysisEngine
from app.agents.schema_discovery import SchemaDiscoveryAgent
from app.contracts.agents import ConversationState, GenericSchemaContext, SemanticIntent
from app.contracts.analytics_response import AnalyticsInsight, AnalyticsRequestResponse
from app.contracts.dashboard import DashboardSource, DashboardSpec, SemanticDisplayMetadata
from app.contracts.query import TextRequest
from app.contracts.root_cause import RootCauseAnalysis, RootCauseRequest
from app.contracts.visualization import AnalyticsResult
from app.services.sensitive_data import collect_sensitive_fields_from_schema, redact_rows
from app.services.voice import VoiceServiceError


class AnalyticsRequestOrchestrator:
    """Compose existing typed agents into one source-neutral text analytics path."""

    def __init__(
        self,
        *,
        context: ConversationContextAgent,
        conversations: ConversationalAnalyticsEngine,
        schema_discovery: SchemaDiscoveryAgent,
        root_cause: RootCauseAnalysisEngine,
        dashboard_composer: DashboardComposer,
        intent: IntentAgent,
        sensitive_patterns: list[str] | None = None,
        sensitive_mask: str = "[REDACTED]",
    ) -> None:
        self._context = context
        self._conversations = conversations
        self._schema_discovery = schema_discovery
        self._root_cause = root_cause
        self._dashboard_composer = dashboard_composer
        self._intent = intent
        self._sensitive_patterns = list(sensitive_patterns or [])
        self._sensitive_mask = sensitive_mask

    async def handle(
        self, request: TextRequest, principal: Mapping[str, object]
    ) -> AnalyticsRequestResponse:
        conversation_id = request.conversation_id or uuid4().hex
        previous = await self._context.load(conversation_id, principal=principal)
        server_id, application_id = self._source(request, previous)
        if request.root_cause is not None:
            return await self._handle_root_cause(
                request, request.root_cause, principal,
                conversation_id, server_id, application_id,
            )

        changed_source = (
            previous.selected_server_id not in {None, server_id}
            or previous.selected_application_id not in {None, application_id}
        )
        initial_intent: SemanticIntent | None = None
        if changed_source or previous.query_state.previous_query is None:
            initial_intent = await self._intent.interpret(request.text)
            discovery_intent = initial_intent
        else:
            discovery_intent = previous.query_state.as_intent(question=request.text)

        catalog_schema: GenericSchemaContext = await self._schema_discovery.discover(
            server_id, application_id, discovery_intent, principal=principal
        )
        if initial_intent and initial_intent.clarification_needed:
            question = initial_intent.clarification_question or "Could you clarify the analysis?"
            state = await self._context.record_turn(
                conversation_id,
                request.text,
                principal=principal,
                intent=initial_intent,
                schema_context=catalog_schema.model_dump(mode="json"),
                server_id=server_id,
                application_id=application_id,
                pending_clarification=question,
            )
            return self._response(
                status="clarification_required",
                summary=question,
                conversation_id=conversation_id,
                server_id=server_id,
                application_id=application_id,
                state=state,
                query=initial_intent,
            )

        turn = await self._conversations.turn(
            conversation_id,
            request.text,
            catalog_schema,
            principal,
            initial_intent=initial_intent,
        )
        if turn.status == "clarification_required" or turn.analysis is None:
            return self._response(
                status="clarification_required",
                summary=turn.clarification or "Could you clarify the analysis?",
                conversation_id=conversation_id,
                server_id=server_id,
                application_id=application_id,
                state=turn.state,
                query=turn.state.query_state.previous_query,
            )

        query = turn.state.query_state.previous_query or discovery_intent
        sensitive_fields = collect_sensitive_fields_from_schema(
            catalog_schema.fields, sensitive_patterns=self._sensitive_patterns
        )
        return await self._complete_analysis(
            query,
            turn.analysis,
            turn.state,
            conversation_id,
            server_id,
            application_id,
            principal=principal,
            sensitive_fields=sensitive_fields,
        )

    async def _complete_analysis(
        self,
        query: SemanticIntent,
        analysis: AnalyticsResult,
        state: ConversationState,
        conversation_id: str,
        server_id: str,
        application_id: str,
        *,
        principal: Mapping[str, object] | None = None,
        sensitive_fields: set[str] | None = None,
    ) -> AnalyticsRequestResponse:
        redacted_rows = redact_rows(
            analysis.result.rows,
            sensitive_fields=sensitive_fields,
            sensitive_patterns=self._sensitive_patterns,
            mask=self._sensitive_mask,
        )
        redacted_result = analysis.result.model_copy(update={"rows": redacted_rows})
        analysis = analysis.model_copy(update={"result": redacted_result})
        artifact_id = uuid4().hex
        dashboard = self._dashboard_composer.compose(
            query,
            [
                DashboardSource(
                    artifact_id=artifact_id,
                    analysis=analysis,
                    semantic_metadata=SemanticDisplayMetadata(
                        title=query.question[:160],
                        description=analysis.visualization.rationale,
                    ),
                )
            ],
        )
        next_state = state.query_state.model_copy(
            update={"dashboard_state": dashboard, "previous_result": analysis}
        )
        state = state.model_copy(update={"query_state": next_state})
        await self._context.save_state(state, principal=principal)
        result = analysis.result
        fields = _result_field_ids(analysis)
        row_count = len(result.rows)
        interpretation = interpret_analysis_result(
            query, analysis, dashboard=dashboard, evidence_fields=fields
        )
        insight = AnalyticsInsight(
            kind="result_summary",
            text=interpretation.summary,
            evidence_fields=fields,
        )
        return self._response(
            status="completed",
            summary=interpretation.summary,
            conversation_id=conversation_id,
            server_id=server_id,
            application_id=application_id,
            state=state,
            query=query,
            analysis=analysis,
            results={artifact_id: analysis},
            dashboard=dashboard,
            insights=[insight],
            interpretation=interpretation,
            recommendation="Refine the result with a dimension, filter, or time range.",
        )

    async def _handle_root_cause(
        self,
        request: TextRequest,
        root_request: RootCauseRequest,
        principal: Mapping[str, object],
        conversation_id: str,
        server_id: str,
        application_id: str,
    ) -> AnalyticsRequestResponse:
        intent = SemanticIntent(
            metric=root_request.metric,
            aggregation=root_request.aggregation,
            question=request.text,
        )
        schema = await self._schema_discovery.discover(
            server_id, application_id, intent, principal=principal
        )
        analysis = await self._root_cause.analyze(root_request, schema, principal)
        state = await self._context.record_turn(
            conversation_id,
            request.text,
            principal=principal,
            intent=intent,
            schema_context=schema.model_dump(mode="json"),
            server_id=server_id,
            application_id=application_id,
            pending_clarification=None,
        )
        return self._response(
            status="completed",
            summary=analysis.interpretation,
            conversation_id=conversation_id,
            server_id=server_id,
            application_id=application_id,
            state=state,
            query=intent,
            insights=[
                AnalyticsInsight(
                    kind="metric_change",
                    text=analysis.interpretation,
                    evidence_fields=[factor.evidence_field for factor in analysis.derived_analysis.factors],
                )
            ],
            recommendation=analysis.recommendation,
            root_cause=analysis,
        )

    @staticmethod
    def _source(request: TextRequest, previous: ConversationState) -> tuple[str, str]:
        server_id = request.server_id or previous.selected_server_id
        application_id = request.application_id or previous.selected_application_id
        if not server_id or not application_id:
            raise VoiceServiceError(
                "source_required", "Select a registered MCP server and application first."
            )
        return server_id, application_id

    @staticmethod
    def _response(
        *,
        status: Literal["completed", "clarification_required"],
        summary: str,
        conversation_id: str,
        server_id: str,
        application_id: str,
        state: ConversationState,
        query: SemanticIntent | None,
        analysis: AnalyticsResult | None = None,
        results: dict[str, AnalyticsResult] | None = None,
        dashboard: DashboardSpec | None = None,
        insights: list[AnalyticsInsight] | None = None,
        interpretation: Any | None = None,
        recommendation: str | None = None,
        root_cause: RootCauseAnalysis | None = None,
    ) -> AnalyticsRequestResponse:
        return AnalyticsRequestResponse(
            status=status,
            summary=summary,
            conversation_id=conversation_id,
            application={"server_id": server_id, "application_id": application_id},
            query=query,
            conversation=state,
            analysis=analysis,
            results=results or {},
            dashboard=dashboard,
            insights=insights or [],
            interpretation=interpretation,
            recommendation=recommendation,
            root_cause=root_cause,
        )


def _result_field_ids(analysis: AnalyticsResult) -> list[str]:
    identifiers: list[str] = []
    for column in analysis.result.columns:
        if isinstance(column, str):
            identifiers.append(column)
        elif isinstance(column, Mapping):
            value = column.get("id", column.get("name"))
            if isinstance(value, str):
                identifiers.append(value)
    if not identifiers and analysis.result.rows:
        identifiers = list(analysis.result.rows[0])
    return identifiers
