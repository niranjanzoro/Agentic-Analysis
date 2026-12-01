from __future__ import annotations

import asyncio

import pytest

from app.agents.conversation_context import ConversationContextAgent
from app.providers.memory import InMemoryPersistenceProvider


def test_conversation_load_rejects_other_user_and_other_tenant() -> None:
    async def run() -> None:
        persistence = InMemoryPersistenceProvider()
        agent = ConversationContextAgent(persistence, max_turns=10)
        owner = {"user_id": "alice", "tenant_id": "tenant-1"}
        other_user = {"user_id": "bob", "tenant_id": "tenant-1"}
        other_tenant = {"user_id": "alice", "tenant_id": "tenant-2"}

        await agent.record_turn("conv-1", "hello", principal=owner)

        # Owner in same tenant succeeds
        loaded = await agent.load("conv-1", principal=owner)
        assert loaded.owner_id == "alice"
        assert loaded.tenant_id == "tenant-1"

        # Other user in same tenant is rejected
        with pytest.raises(Exception):
            await agent.load("conv-1", principal=other_user)

        # Same user_id in different tenant is rejected
        with pytest.raises(Exception):
            await agent.load("conv-1", principal=other_tenant)

        # Missing principal is rejected
        with pytest.raises(Exception):
            await agent.load("conv-1", principal=None)

        # Other user cannot delete
        with pytest.raises(Exception):
            await agent.delete("conv-1", principal=other_user)

        # Owner can delete
        await agent.delete("conv-1", principal=owner)

    asyncio.run(run())
