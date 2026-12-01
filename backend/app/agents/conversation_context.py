from collections.abc import Mapping
from typing import Any

from app.contracts.agents import (
    ConversationQueryState,
    ConversationState,
    ConversationTurn,
    SemanticIntent,
)
from app.providers.interfaces import PersistenceProvider
from app.services.voice import VoiceServiceError


class ConversationAccessError(VoiceServiceError):
    """Raised when conversation access fails ownership, tenant, or principal checks."""


def _principal_identity(principal: Mapping[str, Any] | None) -> tuple[str, str]:
    if not isinstance(principal, Mapping):
        raise ConversationAccessError(
            "conversation_not_found",
            "The requested conversation could not be accessed.",
        )
    user_id = str(principal.get("user_id") or "").strip()
    if not user_id:
        raise ConversationAccessError(
            "conversation_not_found",
            "The requested conversation could not be accessed.",
        )
    tenant_id = str(principal.get("tenant_id") or "default").strip() or "default"
    return user_id, tenant_id


class ConversationContextAgent:
    """Loads and updates generic, typed conversation state through persistence DI."""

    _collection = "conversation_context"

    def __init__(self, persistence: PersistenceProvider, max_turns: int) -> None:
        if max_turns < 1:
            raise ValueError("max_turns must be positive")
        self._persistence = persistence
        self._max_turns = max_turns

    async def load(
        self,
        conversation_id: str,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> ConversationState:
        user_id, tenant_id = _principal_identity(principal)
        value = await self._persistence.load(self._collection, conversation_id)
        if value is None:
            return ConversationState(
                conversation_id=conversation_id,
                owner_id=user_id,
                tenant_id=tenant_id,
            )
        state = ConversationState.model_validate(value)
        if state.owner_id != user_id or state.tenant_id != tenant_id:
            raise ConversationAccessError(
                "conversation_not_found",
                "The requested conversation could not be accessed.",
            )
        return state

    async def record_turn(
        self,
        conversation_id: str,
        user_message: str,
        *,
        principal: Mapping[str, Any] | None = None,
        intent: SemanticIntent | None = None,
        schema_context: Mapping[str, Any] | None = None,
        server_id: str | None = None,
        application_id: str | None = None,
        pending_clarification: str | None = None,
        query_state: ConversationQueryState | None = None,
    ) -> ConversationState:
        user_id, tenant_id = _principal_identity(principal)
        state = await self.load(conversation_id, principal=principal)
        turns = [
            *state.turns,
            ConversationTurn(
                user_message=user_message,
                intent=intent,
                schema_context=dict(schema_context) if schema_context is not None else None,
            ),
        ]
        updated = state.model_copy(
            update={
                "owner_id": state.owner_id or user_id,
                "tenant_id": state.tenant_id or tenant_id,
                "selected_server_id": (
                    server_id if server_id is not None else state.selected_server_id
                ),
                "selected_application_id": (
                    application_id if application_id is not None else state.selected_application_id
                ),
                "turns": turns[-self._max_turns :],
                "pending_clarification": pending_clarification,
                "query_state": query_state if query_state is not None else state.query_state,
            }
        )
        await self._persistence.save(
            self._collection, conversation_id, updated.model_dump(mode="json")
        )
        return updated

    async def save_state(
        self,
        state: ConversationState,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> None:
        user_id, tenant_id = _principal_identity(principal)
        if state.owner_id != user_id or state.tenant_id != tenant_id:
            raise ConversationAccessError(
                "conversation_not_found",
                "The requested conversation could not be accessed.",
            )
        existing = await self._persistence.load(self._collection, state.conversation_id)
        if existing is not None:
            persisted = ConversationState.model_validate(existing)
            if persisted.owner_id != user_id or persisted.tenant_id != tenant_id:
                raise ConversationAccessError(
                    "conversation_not_found",
                    "The requested conversation could not be accessed.",
                )
        await self._persistence.save(
            self._collection, state.conversation_id, state.model_dump(mode="json")
        )

    async def delete(
        self,
        conversation_id: str,
        *,
        principal: Mapping[str, Any] | None = None,
    ) -> None:
        await self.load(conversation_id, principal=principal)
        delete_fn = getattr(self._persistence, "delete", None)
        if callable(delete_fn):
            await delete_fn(self._collection, conversation_id)
