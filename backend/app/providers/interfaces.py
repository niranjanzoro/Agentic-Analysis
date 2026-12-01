from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class LanguageModelProvider(Protocol):
    async def generate(
        self, messages: Sequence[Mapping[str, str]], *, options: Mapping[str, Any]
    ) -> str: ...


@runtime_checkable
class SpeechToTextProvider(Protocol):
    async def transcribe(self, audio: bytes, *, options: Mapping[str, Any]) -> str: ...


@runtime_checkable
class TextToSpeechProvider(Protocol):
    async def synthesize(self, text: str, *, options: Mapping[str, Any]) -> bytes: ...


@runtime_checkable
class AuthenticationProvider(Protocol):
    """Validates an external credential and returns a normalized User mapping."""

    async def authenticate(
        self, credential: str, *, options: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...


@runtime_checkable
class SecretProvider(Protocol):
    def resolve(self, reference: str) -> str: ...


@runtime_checkable
class PersistenceProvider(Protocol):
    async def save(self, collection: str, key: str, value: Mapping[str, Any]) -> None: ...
    async def load(self, collection: str, key: str) -> Mapping[str, Any] | None: ...


@runtime_checkable
class DataSourceProvider(Protocol):
    async def discover(self, scope: Mapping[str, Any]) -> Sequence[Mapping[str, Any]]: ...
    async def execute(
        self, operation: Mapping[str, Any], *, scope: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...


@runtime_checkable
class MCPClientProvider(Protocol):
    async def list_capabilities(self, server_id: str) -> Sequence[Mapping[str, Any]]: ...
    async def read_resource(self, server_id: str, resource_id: str) -> Mapping[str, Any]: ...
    async def invoke(
        self, server_id: str, capability_id: str, arguments: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...


@runtime_checkable
class MCPServerProvider(Protocol):
    async def discover_applications(self) -> Sequence[Mapping[str, Any]]: ...
    async def discover_capabilities(self, application_id: str) -> Sequence[Mapping[str, Any]]: ...
    async def discover_schema(self, application_id: str) -> Mapping[str, Any]: ...
    async def get_table_metadata(self, application_id: str, table_id: str) -> Mapping[str, Any]: ...
    async def get_column_metadata(
        self, application_id: str, table_id: str
    ) -> Mapping[str, Any]: ...
    async def get_relationship_metadata(
        self, application_id: str, table_id: str | None = None
    ) -> Mapping[str, Any]: ...
    async def execute_query(
        self, application_id: str, statement: str, parameters: Mapping[str, Any], limit: int
    ) -> Mapping[str, Any]: ...


@runtime_checkable
class DatabaseProvider(Protocol):
    async def inspect(self, scope: Mapping[str, Any]) -> Sequence[Mapping[str, Any]]: ...
    async def execute_read(
        self, statement: str, parameters: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...


@runtime_checkable
class AuthorizationProvider(Protocol):
    async def authorize(
        self, principal: Mapping[str, Any], action: str, resource: Mapping[str, Any]
    ) -> bool: ...


@runtime_checkable
class VisualizationProvider(Protocol):
    async def render_spec(
        self, data: Mapping[str, Any], *, intent: Mapping[str, Any]
    ) -> Mapping[str, Any]: ...


@runtime_checkable
class AsyncStreamProvider(Protocol):
    def stream(self, payload: Mapping[str, Any]) -> AsyncIterator[Mapping[str, Any]]: ...
