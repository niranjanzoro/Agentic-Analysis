from __future__ import annotations

from importlib import import_module
from typing import Any, TypeVar, cast

from app.config import Settings
from app.providers.interfaces import SpeechToTextProvider, TextToSpeechProvider

SpeechProvider = TypeVar("SpeechProvider", SpeechToTextProvider, TextToSpeechProvider)


class SpeechProviderUnavailable(RuntimeError):
    pass


class DisabledSpeechToTextProvider:
    async def transcribe(self, audio: bytes, *, options: dict[str, Any]) -> str:
        raise SpeechProviderUnavailable("Speech-to-text is not configured.")


class DisabledTextToSpeechProvider:
    async def synthesize(self, text: str, *, options: dict[str, Any]) -> bytes:
        raise SpeechProviderUnavailable("Text-to-speech is not configured.")


def load_speech_to_text_provider(settings: Settings) -> SpeechToTextProvider:
    return cast(
        SpeechToTextProvider,
        _load_provider(
            settings.speech_to_text_provider,
            DisabledSpeechToTextProvider,
            "transcribe",
        ),
    )


def load_text_to_speech_provider(settings: Settings) -> TextToSpeechProvider:
    return cast(
        TextToSpeechProvider,
        _load_provider(
            settings.text_to_speech_provider,
            DisabledTextToSpeechProvider,
            "synthesize",
        ),
    )


def _load_provider(
    configured: str,
    disabled_provider: type[Any],
    method_name: str,
) -> Any:
    """Load a provider class from trusted deployment configuration (module:Class)."""
    name = configured.strip()
    if name.casefold() == "disabled":
        return disabled_provider()
    module_name, separator, class_name = name.partition(":")
    if not separator or not module_name or not class_name:
        raise ValueError("Speech provider must be 'disabled' or a Python module:Class path.")
    try:
        provider_class = getattr(import_module(module_name), class_name)
        provider = provider_class()
    except (ImportError, AttributeError, TypeError) as error:
        raise ValueError("The configured speech provider could not be loaded.") from error
    if not callable(getattr(provider, method_name, None)):
        raise TypeError(f"The configured speech provider must implement {method_name}().")
    return provider
