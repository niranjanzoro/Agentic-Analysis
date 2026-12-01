from __future__ import annotations

import asyncio
import json

import pytest

from app.agents.intent import IntentAgent, IntentAgentError
from app.agents.reliability import AgentBudgetExceeded, AgentExecutionBudget, call_llm_validated
from app.contracts.agents import SemanticIntent


class FlakyLLM:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def generate(self, messages, *, options):
        self.calls += 1
        return self._responses[min(self.calls - 1, len(self._responses) - 1)]


class SlowLLM:
    async def generate(self, messages, *, options):
        await asyncio.sleep(1.0)
        return "{}"


def test_call_llm_validated_retries_malformed_json_then_succeeds() -> None:
    valid = json.dumps(
        {
            "metric": "revenue",
            "dimensions": [],
            "filters": [],
            "time_range": None,
            "aggregation": "sum",
            "sort": [],
            "question": "Total revenue?",
            "clarification_needed": False,
            "clarification_question": None,
        }
    )
    llm = FlakyLLM(["not valid json {{{", valid])
    intent = asyncio.run(
        call_llm_validated(llm, [{"role": "user", "content": "hi"}], SemanticIntent, max_retries=1)
    )
    assert intent.metric == "revenue"
    assert llm.calls == 2


def test_intent_agent_fails_closed_with_controlled_error_on_persistent_bad_json() -> None:
    llm = FlakyLLM(["{bad json", "{still bad"])
    agent = IntentAgent(llm, options={"max_retries": 1})
    with pytest.raises(IntentAgentError):
        asyncio.run(agent.interpret("Show revenue"))
    assert llm.calls == 2


def test_call_llm_validated_enforces_timeout() -> None:
    with pytest.raises(Exception, match="timeout"):
        asyncio.run(
            call_llm_validated(
                SlowLLM(),
                [{"role": "user", "content": "hi"}],
                SemanticIntent,
                timeout_seconds=0.05,
            )
        )


def test_agent_execution_budget_enforces_bounds_and_loop_detection() -> None:
    budget = AgentExecutionBudget(
        max_iterations=2,
        max_tool_calls=5,
        max_tokens=100,
        max_repeated_identical_calls=2,
    )
    budget.record_iteration()
    budget.record_iteration()
    with pytest.raises(AgentBudgetExceeded, match="iterations"):
        budget.record_iteration()

    b2 = AgentExecutionBudget(max_repeated_identical_calls=2)
    b2.record_tool_call("discover_schema", {"application_id": "app1"})
    b2.record_tool_call("discover_schema", {"application_id": "app1"})
    with pytest.raises(AgentBudgetExceeded, match="repeated"):
        b2.record_tool_call("discover_schema", {"application_id": "app1"})

    b3 = AgentExecutionBudget(max_tokens=50)
    with pytest.raises(AgentBudgetExceeded, match="token"):
        b3.record_tokens(51)
