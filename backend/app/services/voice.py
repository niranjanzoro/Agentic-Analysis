from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

from app.contracts.query import TextRequest
from app.providers.interfaces import SpeechToTextProvider, TextToSpeechProvider
from app.providers.language_model import LanguageModelUnavailable
from app.providers.speech import SpeechProviderUnavailable

logger = logging.getLogger(__name__)


class TextRequestHandler(Protocol):
    """The same handler used for typed requests and transcribed requests."""

    async def handle(self, request: TextRequest, principal: Mapping[str, Any]) -> Any: ...


class UserRequestResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    result: Any


class VoiceServiceError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class UserRequestService:
    """One text-request execution path with optional speech input/output adapters."""

    def __init__(
        self,
        handler: TextRequestHandler,
        speech_to_text: SpeechToTextProvider,
        text_to_speech: TextToSpeechProvider,
        *,
        timeout_seconds: float,
        max_audio_bytes: int,
        max_text_characters: int = 20_000,
        speech_to_text_options: Mapping[str, Any] | None = None,
        text_to_speech_options: Mapping[str, Any] | None = None,
        output_media_type: str = "audio/mpeg",
    ) -> None:
        if timeout_seconds <= 0 or max_audio_bytes < 1 or max_text_characters < 1:
            raise ValueError("Voice time, audio, and text limits must be positive.")
        self._handler = handler
        self._stt = speech_to_text
        self._tts = text_to_speech
        self._timeout = timeout_seconds
        self.max_audio_bytes = max_audio_bytes
        self._max_text_characters = max_text_characters
        self._stt_options = dict(speech_to_text_options or {})
        self._tts_options = dict(text_to_speech_options or {})
        self.output_media_type = output_media_type

    async def submit_text(
        self, request: TextRequest, principal: Mapping[str, Any]
    ) -> UserRequestResponse:
        normalized = request.text.strip()
        if not normalized:
            raise VoiceServiceError("empty_request", "A non-empty text request is required.")
        if len(normalized) > self._max_text_characters:
            raise VoiceServiceError("request_too_large", "The text request exceeds its size limit.")
        try:
            async with asyncio.timeout(self._timeout):
                result = await self._handler.handle(
                    request.model_copy(update={"text": normalized}), principal
                )
        except TimeoutError as error:
            raise VoiceServiceError(
                "request_timeout", "The request exceeded its time limit."
            ) from error
        except VoiceServiceError:
            raise
        except LanguageModelUnavailable as error:
            raise VoiceServiceError(
                "language_model_unavailable",
                "A language-model provider is not configured or unavailable.",
            ) from error
        except Exception as error:
            logger.exception("Typed analytics request failed")
            raise VoiceServiceError(
                "request_failed", "The text request could not be completed."
            ) from error
        return UserRequestResponse(text=normalized, result=result)

    async def submit_audio(
        self,
        audio: bytes,
        request: TextRequest,
        principal: Mapping[str, Any],
    ) -> tuple[str, UserRequestResponse]:
        if not audio:
            raise VoiceServiceError("empty_audio", "Audio input is empty.")
        if len(audio) > self.max_audio_bytes:
            raise VoiceServiceError("audio_too_large", "Audio input exceeds its size limit.")
        try:
            async with asyncio.timeout(self._timeout):
                transcript = await self._stt.transcribe(audio, options=self._stt_options)
        except TimeoutError as error:
            raise VoiceServiceError(
                "speech_timeout", "Speech recognition exceeded its time limit."
            ) from error
        except SpeechProviderUnavailable as error:
            raise VoiceServiceError("speech_unavailable", str(error)) from error
        except Exception as error:
            raise VoiceServiceError(
                "speech_failed", "The audio request could not be transcribed."
            ) from error
        if not isinstance(transcript, str) or not transcript.strip():
            raise VoiceServiceError("empty_transcription", "Speech recognition returned no text.")
        response = await self.submit_text(request.model_copy(update={"text": transcript}), principal)
        return response.text, response

    async def synthesize(self, text: str) -> bytes:
        normalized = text.strip()
        if not normalized:
            raise VoiceServiceError("empty_request", "Text to synthesize is empty.")
        if len(normalized) > self._max_text_characters:
            raise VoiceServiceError(
                "request_too_large", "Text to synthesize exceeds its size limit."
            )
        try:
            async with asyncio.timeout(self._timeout):
                audio = await self._tts.synthesize(normalized, options=self._tts_options)
        except TimeoutError as error:
            raise VoiceServiceError(
                "speech_timeout", "Speech synthesis exceeded its time limit."
            ) from error
        except SpeechProviderUnavailable as error:
            raise VoiceServiceError("speech_unavailable", str(error)) from error
        except Exception as error:
            raise VoiceServiceError("speech_failed", "Text-to-speech synthesis failed.") from error
        if not isinstance(audio, bytes) or not audio:
            raise VoiceServiceError(
                "invalid_speech_response", "Speech synthesis returned no audio."
            )
        return audio
