from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents.analytics_request_orchestrator import AnalyticsRequestOrchestrator
from app.agents.conversation_context import ConversationContextAgent
from app.agents.conversational_analytics import ConversationalAnalyticsEngine
from app.agents.dashboard_composition import DashboardComposer
from app.agents.intent import IntentAgent
from app.agents.query_pipeline import AnalyticsQueryPipeline
from app.agents.root_cause_analysis import RootCauseAnalysisEngine, RootCauseExplainer
from app.agents.schema_discovery import SchemaDiscoveryAgent
from app.agents.sql_generation import SQLGenerationAgent
from app.agents.sql_validation import SQLValidationAgent
from app.api.routes import router
from app.contracts.security import Policy
from app.dependencies import get_authorization_service, get_current_user, get_user_request_service
from app.providers.oidc_auth import OIDCAuthenticationProvider
from app.providers.speech import DisabledSpeechToTextProvider, DisabledTextToSpeechProvider
from app.providers.sqlalchemy_persistence import SQLAlchemyPersistenceProvider
from app.security import IdentityService, PolicyAuthorizationService
from app.services.query_execution import QueryExecutionService
from app.services.voice import UserRequestService


class DeterministicSQLiteCatalog:
    """Real SQLite-backed catalog simulating an MCP connector for E2E acceptance."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE sales_records (id INTEGER PRIMARY KEY, tenant_id TEXT, region TEXT, revenue REAL, secret_cost REAL)"
        )
        conn.executemany(
            "INSERT INTO sales_records (tenant_id, region, revenue, secret_cost) VALUES (?, ?, ?, ?)",
            [
                ("tenant-a", "north", 100.0, 40.0),
                ("tenant-a", "south", 200.0, 80.0),
                ("tenant-b", "west", 999.0, 500.0),
            ],
        )
        conn.commit()
        conn.close()

    async def applications(self) -> Mapping[str, Any]:
        return {"applications": [{"id": "sales-app", "query_dialect": "sqlite"}]}

    async def capabilities(self, application_id: str) -> Mapping[str, Any]:
        return {
            "capabilities": [
                {"tool": "list_capabilities"},
                {"tool": "discover_schema"},
                {"tool": "get_table_metadata"},
                {"tool": "get_column_metadata"},
                {"tool": "get_relationship_metadata"},
                {"tool": "execute_query"},
            ]
        }

    async def schema(self, application_id: str) -> Mapping[str, Any]:
        return {"objects": [{"id": "sales_records"}]}

    async def table(self, application_id: str, table_id: str) -> Mapping[str, Any]:
        return {"table": {"id": table_id}}

    async def columns(self, application_id: str, table_id: str) -> Mapping[str, Any]:
        return {
            "columns": [
                {"id": "tenant_id", "type": "VARCHAR"},
                {"id": "region", "type": "VARCHAR"},
                {"id": "revenue", "type": "DECIMAL"},
                {"id": "secret_cost", "type": "DECIMAL"},
            ]
        }

    async def relationships(self, application_id: str, table_id: str | None = None) -> Mapping[str, Any]:
        return {"relationships": []}

    async def query(
        self,
        application_id: str,
        statement: str,
        parameters: Mapping[str, Any] | None,
        limit: int,
    ) -> Mapping[str, Any]:
        # Open SQLite in read-only URI mode to verify DB-level write rejection
        conn = sqlite3.connect(f"file:{self._db_path.as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        cur = conn.execute(statement, dict(parameters or {}))
        rows = [dict(r) for r in cur.fetchall()]
        cols = [{"id": d[0]} for d in cur.description] if cur.description else []
        conn.close()
        return {
            "ok": True,
            "columns": cols,
            "rows": rows[:limit],
            "row_count": min(len(rows), limit),
            "truncated": len(rows) > limit,
        }


class E2ELLM:
    async def generate(self, messages, *, options):
        prompt = messages[-1]["content"]
        if prompt.startswith("Convert the user's analytical request"):
            return json.dumps(
                {
                    "metric": "revenue",
                    "dimensions": ["region"],
                    "filters": [],
                    "time_range": None,
                    "aggregation": "sum",
                    "sort": [],
                    "question": "Revenue by region",
                    "clarification_needed": False,
                    "clarification_question": None,
                }
            )
        if prompt.startswith("Select the discovered entities"):
            return json.dumps(
                {
                    "relevant_entities": [
                        {
                            "entity_id": "sales_records",
                            "reason": "contains revenue and region",
                            "relevant_field_ids": ["region", "revenue", "tenant_id"],
                        }
                    ],
                    "relevant_relationships": [],
                }
            )
        if prompt.startswith("Map the semantic intent"):
            return json.dumps(
                {
                    "base_entity_id": "sales_records",
                    "metric": {"entity_id": "sales_records", "field_id": "revenue"},
                    "dimensions": [{"entity_id": "sales_records", "field_id": "region"}],
                    "filters": [],
                    "aggregation": "sum",
                    "relationships": [],
                    "sort": [],
                }
            )
        return json.dumps({"factor_rank": None, "next_step": "collect_more_observations"})


def test_e2e_acceptance_oidc_rls_persistence_and_read_only_db(tmp_path: Path) -> None:
    db_path = tmp_path / "analytics_data.db"
    state_db = tmp_path / "state.db"
    catalog = DeterministicSQLiteCatalog(db_path)

    # Verify DB-level read-only mode rejects INSERT
    ro_conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        try:
            ro_conn.execute("INSERT INTO sales_records (tenant_id, region, revenue, secret_cost) VALUES ('x', 'y', 1, 1)")
            raise AssertionError("Expected read-only DB error")
        except sqlite3.OperationalError:
            pass
    finally:
        ro_conn.close()

    # OIDC RSA setup
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_dict = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key()))
    jwk_dict.update({"kid": "e2e-kid", "use": "sig", "alg": "RS256"})
    oidc = OIDCAuthenticationProvider(
        issuer_url="https://idp.local",
        audience="analytics-api",
        require_tenant_claim=True,
    )
    oidc._jwks_cache = {"keys": [jwk_dict]}
    oidc._jwks_cache_time = time.time()

    policies = [
        Policy.model_validate(
            {
                "policy_id": "analyst-all",
                "effect": "allow",
                "subjects": {"role_ids": ["analyst"]},
                "actions": ["analytics.*", "data.*"],
                "resource": {
                    "resource_type": "*",
                    "row_filters": {"sales_records": {"tenant_id": "$user.tenant_id"}},
                },
            }
        )
    ]
    authz = PolicyAuthorizationService(policies)
    persistence = SQLAlchemyPersistenceProvider(f"sqlite:///{state_db.as_posix()}")

    llm = E2ELLM()
    context = ConversationContextAgent(persistence, max_turns=10)
    intent = IntentAgent(llm)
    generator = SQLGenerationAgent(llm, max_rows=50)
    validator = SQLValidationAgent(generator, authz, max_rows=50)
    execution = QueryExecutionService(catalog, timeout_seconds=5, max_rows=50)
    pipeline = AnalyticsQueryPipeline(generator, validator, execution)
    orchestrator = AnalyticsRequestOrchestrator(
        context=context,
        conversations=ConversationalAnalyticsEngine(context, intent, pipeline),
        schema_discovery=SchemaDiscoveryAgent(catalog, llm),
        root_cause=RootCauseAnalysisEngine(pipeline, RootCauseExplainer(llm)),
        dashboard_composer=DashboardComposer(),
        intent=intent,
    )
    user_req_svc = UserRequestService(
        orchestrator,
        DisabledSpeechToTextProvider(),
        DisabledTextToSpeechProvider(),
        timeout_seconds=30,
        max_audio_bytes=1_000_000,
    )

    app = FastAPI()
    app.include_router(router)
    app.state.identity_service = IdentityService(oidc, {})
    app.dependency_overrides[get_authorization_service] = lambda: authz
    app.dependency_overrides[get_user_request_service] = lambda: user_req_svc

    now = int(time.time())
    alice_token = jwt.encode(
        {
            "sub": "alice",
            "tenant_id": "tenant-a",
            "roles": ["analyst"],
            "iss": "https://idp.local",
            "aud": "analytics-api",
            "exp": now + 300,
        },
        priv,
        algorithm="RS256",
        headers={"kid": "e2e-kid"},
    )
    bob_token = jwt.encode(
        {
            "sub": "bob",
            "tenant_id": "tenant-b",
            "roles": ["analyst"],
            "iss": "https://idp.local",
            "aud": "analytics-api",
            "exp": now + 300,
        },
        priv,
        algorithm="RS256",
        headers={"kid": "e2e-kid"},
    )

    client = TestClient(app)
    resp = client.post(
        "/requests",
        headers={"Authorization": f"Bearer {alice_token}"},
        json={
            "text": "Revenue by region",
            "server_id": "srv-1",
            "application_id": "sales-app",
            "conversation_id": "e2e-conv-1",
        },
    )
    assert resp.status_code == 200
    body = resp.json()["result"]
    # RLS ensured only tenant-a rows (north=100, south=200) were returned, never tenant-b (west=999)!
    rows = body["analysis"]["result"]["rows"]
    assert len(rows) == 2
    assert sum(r["metric_value"] for r in rows) == 300.0
    assert body["interpretation"]["question"] == "Revenue by region"

    # Cross-user/cross-tenant conversation access rejected with 404
    cross = client.post(
        "/requests",
        headers={"Authorization": f"Bearer {bob_token}"},
        json={
            "text": "Follow up",
            "server_id": "srv-1",
            "application_id": "sales-app",
            "conversation_id": "e2e-conv-1",
        },
    )
    assert cross.status_code == 404

    # Direct malicious SQL rejected with 422
    malicious = client.post(
        "/data/srv-1/applications/sales-app/query",
        headers={"Authorization": f"Bearer {alice_token}"},
        json={"statement": "DROP TABLE sales_records", "parameters": {}, "limit": 5},
    )
    assert malicious.status_code == 422
    persistence.close()
