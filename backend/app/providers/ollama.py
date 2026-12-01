from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import httpx


class OllamaLanguageModelProvider:
    """Replaceable Ollama chat adapter; endpoint and model come from provider options."""

    async def generate(
        self, messages: Sequence[Mapping[str, str]], *, options: Mapping[str, Any]
    ) -> str:
        base_url = options.get("base_url")
        model = options.get("model")
        timeout = options.get("timeout_seconds", 90)
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("Ollama provider option 'base_url' is required.")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("Ollama provider option 'model' is required.")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("Ollama provider option 'timeout_seconds' must be positive.")
        payload = {
            "model": model,
            "messages": [dict(message) for message in messages],
            "stream": False,
            "format": "json",
            "options": options.get("generation_options", {}),
        }
        async with httpx.AsyncClient(timeout=float(timeout)) as client:
            response = await client.post(f"{base_url.rstrip('/')}/api/chat", json=payload)
            response.raise_for_status()
        value = response.json()
        message = value.get("message") if isinstance(value, Mapping) else None
        content = message.get("content") if isinstance(message, Mapping) else None
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("Ollama returned an empty chat response.")
        return content


def build_ollama_options(
    *, base_url: str, model: str, timeout_seconds: float = 90,
    generation_options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Small test/deployment helper that keeps provider choice and model configurable."""
    return {
        "base_url": base_url,
        "model": model,
        "timeout_seconds": timeout_seconds,
        "generation_options": dict(generation_options or {}),
    }
