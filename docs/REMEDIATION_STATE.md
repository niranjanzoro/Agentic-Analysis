# Remediation State — F01: MCP Authentication & Identity Propagation

Last updated: 2026-12-01 (Phases 0-2 Complete)

## Final Verification Results
- `backend/` `py -3.13 -m pytest -q`: **186 passed** (3.47s) — VERIFIED-BY-TEST
- `backend/` `mypy app`: **Success: no issues found in 58 source files** — VERIFIED-BY-TEST
- `connectors/demo_mcp/` `py -3.13 -m pytest -q`: **36 passed, 1 skipped** (`test_database_initialization.py` skipped: no live MySQL) — VERIFIED-BY-TEST
- `frontend/` `npm test` (10 passed), `npm run typecheck`, `npm run lint`, `npm run build`: **passed** — VERIFIED-BY-TEST
- Live Docker / MySQL / MCP container integration: **BLOCKED** (`docker` command not found; no live MySQL/MCP containers running).

## Per-Hypothesis Status

| ID | Status | Evidence Level | Files Touched | Tests Added | Notes |
| --- | --- | --- | --- | --- | --- |
| H1 | **COMPLETED** | VERIFIED-BY-TEST | `backend/app/config.py`, `backend/app/runtime.py`, `backend/app/services/mcp_data.py` | `backend/tests/test_f01_h1_h2.py` | `validate_mcp_startup_config` fails closed on missing service creds/signing key or prod auth opt-out; `catalog_factory` propagates creds & per-request `principal`. |
| H2 | **COMPLETED** | VERIFIED-BY-TEST | `backend/app/adapters/mcp_client.py` | `backend/tests/test_f01_h1_h2.py`, `backend/tests/test_f01_h4_h5_phase2.py` | `StreamableHTTPMCPClient._headers()` fails closed on missing principal/service token/signing key; supports RS256/ES256/HS256 + `kid` + `nbf` + `jti`; cache key includes `(server_id, endpoint, user_id, tenant_id)`. |
| H3 | **COMPLETED** | VERIFIED-BY-TEST | `connectors/demo_mcp/server.py`, `connectors/demo_mcp/data_access.py`, `docker-compose.yml`, `.env.example` | `connectors/demo_mcp/test_mcp_auth.py` | Production guard refuses `mcp_require_auth=False`/`mcp_require_user_context=False`; asymmetric `RS256`/`ES256` with `kid` rotation; `JtiReplayCache` (single-worker); `tools/list` filters to authorized tools only; `_call` enforces independently. |
| H4 | **COMPLETED** | VERIFIED-BY-TEST | `backend/app/api/routes.py`, `backend/app/agents/schema_discovery.py`, `backend/app/services/query_execution.py`, `backend/app/agents/query_pipeline.py`, `backend/app/agents/analytics_request_orchestrator.py` | `backend/tests/test_f01_h4_h5_phase2.py` | All 6 HTTP metadata routes forward `principal` and filter unauthorized tables/columns; `SchemaDiscoveryAgent` & `QueryExecutionService` forward `principal` to `catalog_factory`. |
| H5 | **COMPLETED** | VERIFIED-BY-TEST | `connectors/demo_mcp/server.py`, `backend/app/api/routes.py` | `connectors/demo_mcp/test_mcp_auth.py`, `backend/tests/test_f01_h4_h5_phase2.py` | Every route and MCP operation (`tools/list` and `tools/call`) enforces authN/authZ. |

## Remaining Limitations
- Single-replica in-memory `JtiReplayCache` does not prevent cross-replica `jti` replay in horizontally scaled MCP deployments (requires shared store such as Redis).
- Live Docker/MySQL/MCP container integration is **BLOCKED** in this environment because `docker` is not installed.
