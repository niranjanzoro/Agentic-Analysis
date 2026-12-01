from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class QueryResult(BaseModel):
    """Source-neutral result returned by the execution boundary."""

    model_config = ConfigDict(extra="forbid")

    columns: list[Any]
    rows: list[dict[str, Any]]
    metadata: dict[str, Any] = Field(default_factory=dict)
    execution_time_ms: float = Field(ge=0)
