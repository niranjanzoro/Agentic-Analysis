from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import router
from app.config import Settings
from app.contracts.query import TextRequest
from app.contracts.security import User
from app.dependencies import (
    get_authorization_service,
    get_current_user,
    get_user_request_service,
)
from app.providers.speech import load_speech_to_text_provider
from app.services.voice import UserRequestService


class RecordingTextHandler:
    def __init__(self) -> None:
        self.requests: list[TextRequest] = []
        self.principals: list[Mapping[str, Any]] = []

    async def handle(self, request: TextRequest, principal: Mapping[str, Any]) -> Mapping[str, Any]:
        self.requests.append(request)
        self.principals.append(principal)
        return {"accepted_text": request.text, "request_number": len(self.requests)}


class SyntheticSpeechToText:
    def __init__(self, transcript: str) -> None:
        self.transcript = transcript
        self.audio_inputs: list[bytes] = []
        self.options_seen: list[Mapping[str, Any]] = []

    async def transcribe(self, audio: bytes, *, options: Mapping[str, Any]) -> str:
        self.audio_inputs.append(audio)
        self.options_seen.append(options)
        return self.transcript


class SyntheticTextToSpeech:
    def __init__(self) -> None:
        self.text_inputs: list[str] = []
        self.options_seen: list[Mapping[str, Any]] = []

    async def synthesize(self, text: str, *, options: Mapping[str, Any]) -> bytes:
        self.text_inputs.append(text)
        self.options_seen.append(options)
        return b"synthetic-audio"


class ConfiguredSpeechProvider:
    async def transcribe(self, audio: bytes, *, options: Mapping[str, Any]) -> str:
        return "configured provider transcript"


class AllowAllAuthorization:
    async def authorize(self, principal, action, resource) -> bool:
        return True


def _authorize_test_routes(application: FastAPI) -> None:
    application.dependency_overrides[get_current_user] = lambda: User(user_id="voice-test")
    application.dependency_overrides[get_authorization_service] = AllowAllAuthorization


def test_typed_and_spoken_text_use_the_same_handler_and_tts_is_replaceable() -> None:
    handler = RecordingTextHandler()
    stt = SyntheticSpeechToText("Summarize the latest readings")
    tts = SyntheticTextToSpeech()
    service = UserRequestService(
        handler,
        stt,
        tts,
        timeout_seconds=2,
        max_audio_bytes=100,
        speech_to_text_options={"locale": "en"},
        text_to_speech_options={"voice": "neutral"},
        output_media_type="audio/test",
    )
    application = FastAPI()
    application.include_router(router)
    application.dependency_overrides[get_user_request_service] = lambda: service
    _authorize_test_routes(application)

    with TestClient(application) as client:
        typed = client.post("/requests", json={
            "text": "Summarize the latest readings", "server_id": "source-server",
            "application_id": "sample-source", "conversation_id": "same-session",
        })
        spoken = client.post(
            "/voice/requests",
            content=b"audio bytes",
            headers={
                "content-type": "audio/test", "x-mcp-server-id": "source-server",
                "x-application-id": "sample-source", "x-conversation-id": "same-session",
            },
        )
        speech = client.post("/voice/synthesize", json={"text": "The latest readings are ready."})

    assert typed.status_code == 200
    assert spoken.status_code == 200
    assert (
        typed.json()["result"]["accepted_text"]
        == spoken.json()["result"]["result"]["accepted_text"]
    )
    assert spoken.json()["transcription"] == "Summarize the latest readings"
    assert [request.model_dump(exclude={"text"}) for request in handler.requests] == [
        {"server_id": "source-server", "application_id": "sample-source", "conversation_id": "same-session", "root_cause": None},
        {"server_id": "source-server", "application_id": "sample-source", "conversation_id": "same-session", "root_cause": None},
    ]
    assert [request.text for request in handler.requests] == [
        "Summarize the latest readings", "Summarize the latest readings",
    ]
    assert handler.principals[0] == handler.principals[1]
    assert stt.audio_inputs == [b"audio bytes"]
    assert stt.options_seen == [{"locale": "en"}]
    assert speech.status_code == 200
    assert speech.content == b"synthetic-audio"
    assert speech.headers["content-type"] == "audio/test"
    assert tts.text_inputs == ["The latest readings are ready."]
    assert tts.options_seen == [{"voice": "neutral"}]


def test_voice_route_rejects_non_audio_and_oversized_audio() -> None:
    service = UserRequestService(
        RecordingTextHandler(),
        SyntheticSpeechToText("unused"),
        SyntheticTextToSpeech(),
        timeout_seconds=1,
        max_audio_bytes=4,
    )
    application = FastAPI()
    application.include_router(router)
    application.dependency_overrides[get_user_request_service] = lambda: service
    _authorize_test_routes(application)

    with TestClient(application) as client:
        wrong_type = client.post("/voice/requests", content=b"data")
        too_large = client.post(
            "/voice/requests", content=b"12345", headers={"content-type": "audio/wav"}
        )

    assert wrong_type.status_code == 415
    assert too_large.status_code == 413


def test_provider_selection_comes_from_configuration() -> None:
    settings = Settings(
        speech_to_text_provider=f"{__name__}:ConfiguredSpeechProvider",
        speech_to_text_options_json='{"credential_ref": "runtime-secret-reference"}',
    )
    provider = load_speech_to_text_provider(settings)
    assert isinstance(provider, ConfiguredSpeechProvider)
    assert settings.speech_to_text_options == {"credential_ref": "runtime-secret-reference"}
