from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest

from app.providers.development_auth import DevelopmentAuthenticationProvider
from app.providers.language_model import load_language_model_provider
from app.security import InvalidCredential


def test_development_authentication_uses_a_configured_secret_and_is_development_only() -> None:
    provider = DevelopmentAuthenticationProvider()
    options: Mapping[str, Any] = {
        "token": "runtime-only-secret",
        "environment": "development",
        "user": {"user_id": "configured-user", "roles": [{"role_id": "local-reader"}]},
    }
    user = asyncio.run(provider.authenticate("runtime-only-secret", options=options))
    assert user["user_id"] == "configured-user"
    with pytest.raises(InvalidCredential):
        asyncio.run(provider.authenticate("wrong-secret", options=options))
    with pytest.raises(RuntimeError, match="only available in development"):
        asyncio.run(
            provider.authenticate(
                "runtime-only-secret", options={**options, "environment": "production"}
            )
        )


def test_ollama_adapter_is_selected_by_configuration_and_uses_model_options(monkeypatch) -> None:
    observed: dict[str, Any] = {}

    class Response:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> Mapping[str, Any]:
            return {"message": {"content": '{"metric":"signal"}'}}

    class Client:
        def __init__(self, *, timeout: float) -> None:
            observed["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url: str, *, json: Mapping[str, Any]) -> Response:
            observed["url"] = url
            observed["payload"] = dict(json)
            return Response()

    monkeypatch.setattr("app.providers.ollama.httpx.AsyncClient", Client)
    provider = load_language_model_provider("app.providers.ollama:OllamaLanguageModelProvider")
    result = asyncio.run(
        provider.generate(
            [{"role": "user", "content": "Return a structured signal intent."}],
            options={
                "base_url": "http://model-service:11434/",
                "model": "configured-model-reference",
                "timeout_seconds": 47,
                "generation_options": {"temperature": 0},
            },
        )
    )
    assert result == '{"metric":"signal"}'
    assert observed["url"] == "http://model-service:11434/api/chat"
    assert observed["timeout"] == 47
    assert observed["payload"]["model"] == "configured-model-reference"
    assert observed["payload"]["options"] == {"temperature": 0}
