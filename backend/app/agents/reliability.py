from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from app.providers.interfaces import LanguageModelProvider

T = TypeVar("T", bound=BaseModel)


class AgentReliabilityError(ValueError):
    """Controlled failure when LLM output or agent execution exceeds reliability bounds."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class AgentBudgetExceeded(AgentReliabilityError):
    """Raised when iteration, tool-call, token, wall-clock, or loop bounds are hit."""


def strip_markdown_json_fence(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


async def call_llm_validated(
    language_model: LanguageModelProvider,
    messages: Sequence[Mapping[str, str]],
    model_cls: type[T],
    *,
    options: Mapping[str, Any] | None = None,
    max_retries: int = 1,
    timeout_seconds: float = 30.0,
    preprocess: Callable[[Any], Any] | None = None,
    error_factory: Callable[[str], Exception] | None = None,
) -> T:
    """Invoke LLM with timeout, bounded retry on malformed JSON/schema, and fail-closed validation."""
    current_messages = [dict(m) for m in messages]
    last_error: Exception | None = None
    attempts = max(0, max_retries) + 1
    for attempt in range(attempts):
        try:
            async with asyncio.timeout(timeout_seconds):
                raw = await language_model.generate(current_messages, options=dict(options or {}))
        except TimeoutError as error:
            raise AgentReliabilityError(
                "llm_timeout", "Language model call exceeded its configured timeout."
            ) from error
        try:
            parsed = json.loads(strip_markdown_json_fence(raw))
            if preprocess is not None:
                parsed = preprocess(parsed)
            return model_cls.model_validate(parsed)
        except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as error:
            last_error = error
            if attempt + 1 < attempts:
                current_messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Your previous output was not valid JSON matching the required schema. "
                            "Return strictly valid JSON only."
                        ),
                    }
                )
    if error_factory is not None:
        raise error_factory("The language model returned invalid structured output.") from last_error
    raise AgentReliabilityError(
        "invalid_model_output", "The language model returned invalid structured output."
    ) from last_error


class AgentExecutionBudget:
    """Enforces bounded iterations, tool calls, tokens, wall-clock time, and loop detection."""

    def __init__(
        self,
        *,
        max_iterations: int = 6,
        max_tool_calls: int = 12,
        max_tokens: int = 16384,
        max_wall_clock_seconds: float = 45.0,
        max_repeated_identical_calls: int = 2,
    ) -> None:
        self.max_iterations = max_iterations
        self.max_tool_calls = max_tool_calls
        self.max_tokens = max_tokens
        self.max_wall_clock_seconds = max_wall_clock_seconds
        self.max_repeated_identical_calls = max_repeated_identical_calls
        self._started = time.monotonic()
        self.iterations = 0
        self.tool_calls = 0
        self.tokens = 0
        self._call_counts: dict[tuple[str, str], int] = {}

    def check_time(self) -> None:
        if (time.monotonic() - self._started) > self.max_wall_clock_seconds:
            raise AgentBudgetExceeded(
                "agent_timeout", "Agent execution exceeded its wall-clock time limit."
            )

    def record_iteration(self) -> None:
        self.check_time()
        self.iterations += 1
        if self.iterations > self.max_iterations:
            raise AgentBudgetExceeded(
                "iteration_limit_exceeded", "Agent execution exceeded maximum iterations."
            )

    def record_tokens(self, token_count: int) -> None:
        self.tokens += max(0, token_count)
        if self.tokens > self.max_tokens:
            raise AgentBudgetExceeded(
                "token_limit_exceeded", "Agent execution exceeded maximum token budget."
            )

    def record_tool_call(self, tool_name: str, arguments: Mapping[str, Any] | None = None) -> None:
        self.check_time()
        self.tool_calls += 1
        if self.tool_calls > self.max_tool_calls:
            raise AgentBudgetExceeded(
                "tool_call_limit_exceeded", "Agent execution exceeded maximum tool calls."
            )
        canonical_args = json.dumps(dict(arguments or {}), sort_keys=True, default=str)
        key = (tool_name, canonical_args)
        self._call_counts[key] = self._call_counts.get(key, 0) + 1
        if self._call_counts[key] > self.max_repeated_identical_calls:
            raise AgentBudgetExceeded(
                "repeated_tool_call_loop",
                f"Detected repeated identical tool calls to {tool_name}.",
            )
