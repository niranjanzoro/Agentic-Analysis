from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from app.contracts.query_plan import ValidatedQuery
from app.contracts.security import Policy, Role, User
from app.security import PolicyAuthorizationService
from app.services.query_execution import QueryExecutionService


class CaptureAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def record(self, event: Mapping[str, Any]) -> None:
        self.events.append(dict(event))


def test_audit_events_include_required_fields_and_detect_suspicious_activity() -> None:
    async def run() -> CaptureAudit:
        audit = CaptureAudit()
        policy = Policy.model_validate(
            {
                "policy_id": "allow-db",
                "effect": "allow",
                "subjects": {"role_ids": ["analyst"]},
                "actions": ["analytics.read_query"],
                "resource": {"resource_type": "query", "application_id": "allowed-db"},
            }
        )
        authz = PolicyAuthorizationService([policy], audit_sink=audit)
        user = User(user_id="u-1", tenant_id="tenant-1", roles=[Role(role_id="analyst")])

        # Allow
        await authz.authorize(
            user.model_dump(mode="json"),
            "analytics.read_query",
            {
                "tenant_id": "tenant-1",
                "server_id": "srv-1",
                "application_id": "allowed-db",
                "operation": "read",
                "query_fingerprint": "abc123def456",
            },
        )
        # Repeated denials -> triggers suspicious activity event
        for _ in range(3):
            await authz.authorize(
                user.model_dump(mode="json"),
                "analytics.read_query",
                {
                    "tenant_id": "tenant-1",
                    "server_id": "srv-1",
                    "application_id": "forbidden-db",
                    "operation": "read",
                },
            )
        return audit

    audit = asyncio.run(run())
    decisions = [e for e in audit.events if e.get("event") == "authorization.decision"]
    suspicious = [e for e in audit.events if e.get("event") == "security.suspicious_activity"]
    assert len(decisions) == 4
    assert decisions[0]["outcome"] == "allow"
    assert decisions[0]["tenant_id"] == "tenant-1"
    assert decisions[0]["timestamp"]
    assert decisions[0]["query_fingerprint"] == "abc123def456"
    assert len(suspicious) >= 1


def test_query_execution_audit_excludes_secrets_and_result_rows() -> None:
    class FakeCatalog:
        async def query(self, application_id, statement, parameters, limit):
            return {
                "ok": True,
                "columns": [{"id": "secret_ssn"}],
                "rows": [{"secret_ssn": "999-00-1111"}],
                "row_count": 1,
                "truncated": False,
            }

    async def run() -> CaptureAudit:
        audit = CaptureAudit()
        svc = QueryExecutionService(FakeCatalog(), timeout_seconds=5, max_rows=10, audit_logger=audit)
        await svc.execute(
            ValidatedQuery(
                server_id="srv-1",
                application_id="app-1",
                statement="SELECT secret_ssn FROM users LIMIT 1",
                parameters={"api_token": "super-secret-token-value"},
                limit=1,
                validation_id="val-1",
            )
        )
        return audit

    audit = asyncio.run(run())
    assert len(audit.events) == 1
    event = audit.events[0]
    assert event["outcome"] == "success"
    assert event["timestamp"]
    assert event["query_fingerprint"]
    serialized = str(event)
    assert "999-00-1111" not in serialized
    assert "super-secret-token-value" not in serialized
