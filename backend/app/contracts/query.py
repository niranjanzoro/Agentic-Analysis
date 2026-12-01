from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.root_cause import RootCauseRequest


class ReadQueryRequest(BaseModel):
    statement: str = Field(min_length=1)
    parameters: dict[str, Any] = Field(default_factory=dict)
    limit: int | None = Field(default=None, ge=1)


class TextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=20_000)
    server_id: str | None = Field(default=None, min_length=1, max_length=200)
    application_id: str | None = Field(default=None, min_length=1, max_length=200)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=200)
    root_cause: RootCauseRequest | None = None


class SpeechSynthesisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=20_000)
