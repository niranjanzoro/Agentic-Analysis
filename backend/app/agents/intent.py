import json
from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from app.agents.prompt_safety import UNTRUSTED_DATA_INSTRUCTION, frame_untrusted_data
from app.agents.reliability import call_llm_validated
from app.contracts.agents import ConversationIntentUpdate, SemanticIntent
from app.providers.interfaces import LanguageModelProvider


class IntentAgentError(ValueError):
    pass


class IntentAgent:
    """Turns natural-language input into semantic intent, never physical schema."""

    def __init__(
        self,
        language_model: LanguageModelProvider,
        options: Mapping[str, Any] | None = None,
    ) -> None:
        self._language_model = language_model
        self._options = dict(options or {})

    async def interpret(
        self, message: str, context: Mapping[str, Any] | None = None
    ) -> SemanticIntent:
        if not message.strip():
            raise IntentAgentError("A non-empty user message is required.")
        payload = {"message": message, "conversation_context": dict(context or {})}
        prompt = (
            "Convert the user's analytical request into one JSON object with keys: metric, "
            "dimensions, filters, time_range, aggregation, sort, question, clarification_needed, "
            "clarification_question. Keep metric, dimensions, filter attributes, time range, and "
            "aggregation semantic. Do not invent database, table, column, or SQL representations. "
            "Use null for unknown optional values. "
            "Each filter must have attribute, operator, and value. Return JSON only.\n"
            f"{UNTRUSTED_DATA_INSTRUCTION}\n"
            + frame_untrusted_data("intent_request", payload)
        )
        def _normalize_intent(value: Any) -> Any:
            if isinstance(value, dict):
                for key in ("dimensions", "filters", "sort"):
                    if value.get(key) is None:
                        value[key] = []
            return value

        return await call_llm_validated(
            self._language_model,
            [{"role": "user", "content": prompt}],
            SemanticIntent,
            options=self._options,
            max_retries=int(self._options.get("max_retries", 0)),
            timeout_seconds=float(self._options.get("timeout_seconds", 30.0)),
            preprocess=_normalize_intent,
            error_factory=lambda _msg: IntentAgentError(
                "The language model returned an invalid semantic intent."
            ),
        )

    async def interpret_update(
        self,
        message: str,
        *,
        query_state: Mapping[str, Any],
        schema_context: Mapping[str, Any],
    ) -> ConversationIntentUpdate:
        """Extract a semantic patch against structured state and discovered metadata."""
        if not message.strip():
            raise IntentAgentError("A non-empty user message is required.")
        payload = {
            "message": message,
            "current_query_state": dict(query_state),
            "discovered_schema": dict(schema_context),
        }
        prompt = (
            "Interpret this turn as a structured update to the current analytical query. "
            "Return JSON with operation (new_query, refine, clarify), metric, dimensions, "
            "filters, time_range, aggregation, sort, limit, question, clarification_question. "
            "For refine, include only properties changed or added by this turn; use null for "
            "omitted scalar properties and null (not []) for omitted list properties. A new "
            "request uses new_query and supplies its complete semantic query. Use only concepts "
            "supported by the discovered schema. Never emit physical SQL or frontend code. "
            "A temporal-only follow-up must preserve other state by omitting it. A breakdown "
            "adds dimensions; a filter adds filter objects. If unresolved, choose clarify. "
            "Return JSON only.\n"
            f"{UNTRUSTED_DATA_INSTRUCTION}\n"
            + frame_untrusted_data("conversation_update", payload)
        )
        return await call_llm_validated(
            self._language_model,
            [{"role": "user", "content": prompt}],
            ConversationIntentUpdate,
            options=self._options,
            max_retries=int(self._options.get("max_retries", 0)),
            timeout_seconds=float(self._options.get("timeout_seconds", 30.0)),
            error_factory=lambda _msg: IntentAgentError(
                "The language model returned an invalid conversation update."
            ),
        )
