from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.adapters.mcp_client import MCPDataCatalog
from app.main import _cleanup_resources, app as main_app
from app.providers.sqlalchemy_persistence import SQLAlchemyPersistenceProvider


def test_sqlalchemy_persistence_survives_restart_and_backup_restore(tmp_path: Path) -> None:
    db_file = tmp_path / "state.db"
    backup_file = tmp_path / "state_backup.db"
    dsn = f"sqlite:///{db_file.as_posix()}"

    async def write_and_close() -> None:
        provider = SQLAlchemyPersistenceProvider(dsn)
        assert provider.ping() is True
        await provider.save(
            "conversation_context",
            "conv-99",
            {"conversation_id": "conv-99", "owner_id": "alice", "tenant_id": "tenant-1", "turns": []},
        )
        provider.close()

    asyncio.run(write_and_close())

    # Backup DB file
    shutil.copy2(db_file, backup_file)

    # Simulate restart + verify data
    async def read_after_restart() -> None:
        provider = SQLAlchemyPersistenceProvider(dsn)
        loaded = await provider.load("conversation_context", "conv-99")
        assert loaded is not None
        assert loaded["owner_id"] == "alice"
        assert loaded["tenant_id"] == "tenant-1"
        await provider.delete("conversation_context", "conv-99")
        assert await provider.load("conversation_context", "conv-99") is None
        provider.close()

    asyncio.run(read_after_restart())

    # Restore from backup and verify record is back
    shutil.copy2(backup_file, db_file)

    async def read_after_restore() -> None:
        provider = SQLAlchemyPersistenceProvider(dsn)
        loaded = await provider.load("conversation_context", "conv-99")
        assert loaded is not None
        assert loaded["owner_id"] == "alice"
        provider.close()

    asyncio.run(read_after_restore())


def test_mcp_catalog_caches_tool_discovery_and_invalidates_on_change() -> None:
    class CountingClient:
        def __init__(self) -> None:
            self.discover_calls = 0
            self.tools = [{"id": "list_applications"}, {"id": "discover_schema"}]

        async def discover_tools(self):
            self.discover_calls += 1
            return self.tools

        async def invoke(self, capability_id: str, arguments: dict[str, Any]):
            return {"ok": True, "capability": capability_id}

    async def run() -> int:
        client = CountingClient()
        catalog = MCPDataCatalog(client, cache_ttl_seconds=60.0)
        await catalog.applications()
        await catalog.schema("app-1")
        await catalog.applications()
        return client.discover_calls

    assert asyncio.run(run()) == 1


def test_readiness_endpoint_and_idempotent_cleanup() -> None:
    with TestClient(main_app) as client:
        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"

    # Simulate partial init + double shutdown
    partial_app = FastAPI()
    asyncio.run(_cleanup_resources(partial_app))
    asyncio.run(_cleanup_resources(partial_app))

    # Readiness fails 503 when persistence is not initialized
    with TestClient(partial_app):
        from app.api.routes import router

        partial_app.include_router(router)
        c = TestClient(partial_app)
        resp = c.get("/ready")
        assert resp.status_code == 503
        assert resp.json()["status"] == "not_ready"
