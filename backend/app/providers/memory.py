from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any


class InMemoryPersistenceProvider:
    """Process-local implementation of the generic persistence contract for development."""

    def __init__(self) -> None:
        self._values: dict[tuple[str, str], dict[str, Any]] = {}

    async def save(self, collection: str, key: str, value: Mapping[str, Any]) -> None:
        self._values[(collection, key)] = copy.deepcopy(dict(value))

    async def load(self, collection: str, key: str) -> Mapping[str, Any] | None:
        value = self._values.get((collection, key))
        return copy.deepcopy(value) if value is not None else None

    async def delete(self, collection: str, key: str) -> None:
        self._values.pop((collection, key), None)
