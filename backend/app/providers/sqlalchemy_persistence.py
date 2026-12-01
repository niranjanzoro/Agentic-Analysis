from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Column, DateTime, MetaData, PrimaryKeyConstraint, String, Table, Text, create_engine, delete, select, text
from sqlalchemy.engine import Engine


class SQLAlchemyPersistenceProvider:
    """Durable SQL-backed PersistenceProvider supporting MySQL and SQLite."""

    def __init__(self, dsn: str = "sqlite:///./analytics_state.db") -> None:
        connect_args = {"check_same_thread": False} if dsn.startswith("sqlite") else {}
        self._engine: Engine = create_engine(dsn, pool_pre_ping=True, connect_args=connect_args)
        self._metadata = MetaData()
        self._table = Table(
            "persistence_records",
            self._metadata,
            Column("collection", String(128), nullable=False),
            Column("record_key", String(255), nullable=False),
            Column("owner_id", String(255), nullable=True),
            Column("tenant_id", String(255), nullable=True),
            Column("payload_json", Text, nullable=False),
            Column("updated_at", DateTime(timezone=True), nullable=False),
            PrimaryKeyConstraint("collection", "record_key", name="pk_persistence_records"),
        )
        self._metadata.create_all(self._engine)

    async def save(self, collection: str, key: str, value: Mapping[str, Any]) -> None:
        payload_dict = dict(value)
        serialized = json.dumps(payload_dict, ensure_ascii=False, default=str)
        owner_id = str(payload_dict["owner_id"]) if payload_dict.get("owner_id") else None
        tenant_id = str(payload_dict["tenant_id"]) if payload_dict.get("tenant_id") else None
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            existing = conn.execute(
                select(self._table.c.record_key).where(
                    self._table.c.collection == collection,
                    self._table.c.record_key == key,
                )
            ).first()
            if existing is None:
                conn.execute(
                    self._table.insert().values(
                        collection=collection,
                        record_key=key,
                        owner_id=owner_id,
                        tenant_id=tenant_id,
                        payload_json=serialized,
                        updated_at=now,
                    )
                )
            else:
                conn.execute(
                    self._table.update()
                    .where(
                        self._table.c.collection == collection,
                        self._table.c.record_key == key,
                    )
                    .values(
                        owner_id=owner_id,
                        tenant_id=tenant_id,
                        payload_json=serialized,
                        updated_at=now,
                    )
                )

    async def load(self, collection: str, key: str) -> Mapping[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                select(self._table.c.payload_json).where(
                    self._table.c.collection == collection,
                    self._table.c.record_key == key,
                )
            ).first()
        if row is None:
            return None
        loaded = json.loads(row[0])
        return copy.deepcopy(loaded) if isinstance(loaded, dict) else None

    async def delete(self, collection: str, key: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                delete(self._table).where(
                    self._table.c.collection == collection,
                    self._table.c.record_key == key,
                )
            )

    def ping(self) -> bool:
        try:
            with self._engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    def close(self) -> None:
        self._engine.dispose()
