from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

for _candidate in (Path(".env"), Path("../.env")):
    if _candidate.is_file():
        load_dotenv(_candidate, override=False)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore"
    )

    app_name: str = "Enterprise Analytics Platform"
    app_env: str = "development"
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    allowed_origins: str = "http://localhost:5173"
    mcp_server_urls_json: str = "{}"
    mcp_timeout_seconds: int = 15
    mcp_require_auth: bool = True
    mcp_service_token: str = ""
    mcp_service_tokens_json: str = "{}"
    mcp_context_algorithm: str = "RS256"
    mcp_context_signing_private_key: str = ""
    mcp_context_signing_key: str = ""
    mcp_context_signing_key_id: str = "default"
    mcp_context_issuer: str = "analytics-backend"
    mcp_context_ttl_seconds: int = Field(default=60, ge=5, le=300)
    local_auth_secret: str = ""
    query_execution_timeout_seconds: float = 30
    query_max_rows: int = 100
    conversation_max_turns: int = Field(default=30, ge=1, le=500)
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    agent_max_iterations: int = Field(default=6, ge=1, le=20)
    agent_max_tool_calls: int = Field(default=12, ge=1, le=50)
    agent_max_tokens: int = Field(default=16384, ge=256)
    agent_timeout_seconds: float = Field(default=45.0, gt=0)
    rate_limit_requests_per_minute: int = Field(default=60, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024)
    max_concurrent_requests_per_tenant: int = Field(default=10, ge=1)
    sensitive_field_patterns_json: str = "[]"
    sensitive_mask_value: str = "[REDACTED]"
    persistence_provider: str = "app.providers.sqlalchemy_persistence:SQLAlchemyPersistenceProvider"
    persistence_dsn: str = "sqlite:///./analytics_state.db"
    language_model_provider: str = "disabled"
    language_model_options_json: str = "{}"
    speech_to_text_provider: str = "disabled"
    speech_to_text_options_json: str = "{}"
    text_to_speech_provider: str = "disabled"
    text_to_speech_options_json: str = "{}"
    voice_timeout_seconds: float = Field(default=60, gt=0)
    voice_max_audio_bytes: int = Field(default=15_000_000, gt=0)
    voice_output_media_type: str = "audio/mpeg"
    authentication_provider: str = "disabled"
    authentication_options_json: str = "{}"
    oidc_provider_url: str = ""
    oidc_client_id: str = ""
    oidc_audience: str = ""
    oidc_jwks_url: str = ""
    oidc_required_claims_json: str = "{}"
    oidc_timeout_seconds: float = 10.0
    oidc_tenant_claim: str = "tenant_id"
    secret_provider: str = "app.security:EnvironmentSecretProvider"
    authorization_policies_json: str = "[]"

    @property
    def mcp_server_urls(self) -> dict[str, str]:
        import json

        decoded = json.loads(self.mcp_server_urls_json)
        if not isinstance(decoded, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in decoded.items()
        ):
            raise ValueError("MCP server URL configuration must be a string-to-string JSON object")
        return decoded

    @property
    def mcp_service_tokens(self) -> dict[str, str]:
        import json

        decoded = json.loads(self.mcp_service_tokens_json)
        if not isinstance(decoded, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in decoded.items()
        ):
            raise ValueError("MCP service tokens configuration must be a string-to-string JSON object")
        return decoded

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            raise ValueError("Unsupported logging level")
        return normalized

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]

    @property
    def speech_to_text_options(self) -> dict[str, object]:
        return _options_mapping(self.speech_to_text_options_json, "speech-to-text")

    @property
    def text_to_speech_options(self) -> dict[str, object]:
        return _options_mapping(self.text_to_speech_options_json, "text-to-speech")

    @property
    def language_model_options(self) -> dict[str, object]:
        return _options_mapping(self.language_model_options_json, "language-model")

    @property
    def authentication_options(self) -> dict[str, object]:
        return _options_mapping(self.authentication_options_json, "authentication")

    @property
    def authorization_policies(self) -> list[dict[str, object]]:
        import json

        value = json.loads(self.authorization_policies_json)
        if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
            raise ValueError("Authorization policies must be a JSON array of objects.")
        return value

    @property
    def sensitive_field_patterns(self) -> list[str]:
        import json

        value = json.loads(self.sensitive_field_patterns_json)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError("Sensitive field patterns must be a JSON array of strings.")
        return value


def _options_mapping(raw: str, label: str) -> dict[str, object]:
    import json

    value = json.loads(raw)
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{label} provider options must be a JSON object.")
    return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
