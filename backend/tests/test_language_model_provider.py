from __future__ import annotations

import asyncio
import sys
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from app.config import Settings
from app.providers.interfaces import LanguageModelProvider
from app.providers.language_model import (
    DisabledLanguageModelProvider,
    LanguageModelUnavailable,
    load_language_model_provider,
)


class ReplaceableModel:
    async def generate(
        self, messages: Sequence[Mapping[str, str]], *, options: Mapping[str, Any]
    ) -> str:
        return str(options.get("response", "ok"))


def test_language_model_provider_is_selected_by_configuration(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "configured_model_adapter", sys.modules[__name__])
    settings = Settings(
        language_model_provider="configured_model_adapter:ReplaceableModel",
        language_model_options_json='{"response":"configured"}',
    )
    provider = load_language_model_provider(settings.language_model_provider)
    assert isinstance(provider, LanguageModelProvider)
    response = asyncio.run(provider.generate([], options=settings.language_model_options))
    assert response == "configured"


def test_disabled_language_model_provider_fails_explicitly() -> None:
    provider = load_language_model_provider("disabled")
    assert isinstance(provider, DisabledLanguageModelProvider)
    with pytest.raises(LanguageModelUnavailable):
        asyncio.run(provider.generate([], options={}))
