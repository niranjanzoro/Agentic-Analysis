from __future__ import annotations

from collections.abc import Mapping, Sequence
from importlib import import_module
from typing import Any, cast

from app.providers.interfaces import LanguageModelProvider


class LanguageModelUnavailable(RuntimeError):
    pass


class DisabledLanguageModelProvider:
    async def generate(
        self, messages: Sequence[Mapping[str, str]], *, options: Mapping[str, Any]
    ) -> str:
        raise LanguageModelUnavailable("A language-model provider is not configured.")


def load_language_model_provider(configured: str) -> LanguageModelProvider:
    """Load a replaceable model adapter from trusted deployment configuration."""
    name = configured.strip()
    if name.casefold() == "disabled":
        return DisabledLanguageModelProvider()
    module_name, separator, class_name = name.partition(":")
    if not separator or not module_name or not class_name:
        raise ValueError("Language-model provider must be 'disabled' or a module:Class path.")
    try:
        provider_class = getattr(import_module(module_name), class_name)
        provider = provider_class()
    except (ImportError, AttributeError, TypeError) as error:
        raise ValueError("The configured language-model provider could not be loaded.") from error
    if not callable(getattr(provider, "generate", None)):
        raise TypeError("The configured language-model provider must implement generate().")
    return cast(LanguageModelProvider, provider)
