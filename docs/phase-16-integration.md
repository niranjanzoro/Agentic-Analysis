# Phase 16: End-to-end integration and runtime completion

## Runtime composition

FastAPI builds a single `AnalyticsRequestOrchestrator` at application startup. It composes the existing intent, conversation, schema discovery, semantic planning, SQL generation and validation, authorization, MCP execution, visualization, dashboard, insight, and root-cause components. Typed requests and transcribed voice requests both reach the same `TextRequestHandler` with the authenticated principal and source context.

The MCP server catalog is selected by the configured server ID and URL map. Application, entity, field, relationship, capability, result, and dashboard references come from discovery or validated runtime artifacts. Runtime agent code contains no demo-schema branches. MCP providers and LLM/authentication providers remain replaceable through their typed interfaces and configuration.

## Local runtime configuration

Copy `.env.example` to `.env`. Set non-empty local-only values for `MYSQL_PASSWORD`, `MYSQL_ROOT_PASSWORD`, and `DEV_AUTH_TOKEN`. Keep the values outside source control. `AUTHENTICATION_PROVIDER` selects the development identity adapter, while authorization remains defined by `AUTHORIZATION_POLICIES_JSON`. `LANGUAGE_MODEL_PROVIDER` and `LANGUAGE_MODEL_OPTIONS_JSON` select the adapter and endpoint; `OLLAMA_MODEL` chooses the model pulled and used by Compose. The example model value is deployment configuration, not an analytics-agent constant.

Run `docker compose up --build` from the repository root. On first start, Compose pulls the configured model and MySQL runs demo initialization SQL against a fresh data volume. To initialize edited demo SQL after a prior run, remove the local Compose data volume only when its contents are disposable, then start Compose again. Enter the development token in the frontend connection panel and select a discovered application. Voice routes remain unavailable until a configured STT/TTS provider is installed; typed analytics uses the configured language model and MCP services.

The demo MySQL schemas and records are isolated to `demo-data/mysql/init`; the connector obtains them through the MySQL reflection adapter. Replace the connector/provider or register another MCP server without changing analytics agents. The checked-in `.env.example` intentionally contains blank secrets, so the stack must not be started with those placeholders unchanged.

## Automated end-to-end coverage

`backend/tests/test_analytics_request_orchestrator.py` exercises the real FastAPI routes, configured policy authorization, schema discovery, semantic planner, SQL generation/validation, query pipeline, result visualization, and dashboard composition with an in-memory SQLite catalog fixture. It covers aggregation, filtering, grouping, ranking, time series, multi-table joins, lead-like/sales-like/worker-like and unrelated synthetic schemas, multi-turn refinement, root-cause analysis, denied access, dangerous SQL, and an unknown schema. `connectors/demo_mcp/test_separation.py` scans reusable backend/frontend/contracts code for demonstration schema identifiers and checks that connector metadata comes from runtime reflection.

These tests traverse the production agent pipeline through the `MCPDataCatalog` interface, with an in-process SQLite implementation of that contract. In addition, a live request to the FastAPI `/requests` route used the configured local `llama3.1:8b` Ollama endpoint and an unrelated synthetic SQLite schema; it completed with two grouped result rows, a generic bar visualization, and one dashboard widget. The request exposed model variations (`null` for optional arrays, an aggregate synonym, and an unsupported temporal bucket/relationship); the runtime now normalizes only these generic contract-level variations against the schema and validates the resulting plan.

This workstation still cannot prove the Compose deployment, Streamable HTTP MCP transport, MySQL-backed demo sources, or a browser-to-live-server request because Docker is not installed. The live model request used FastAPI and the shared orchestrator with a SQLite catalog fixture, not the deployed MCP/MySQL connector. Thus the agent pipeline has a real-provider request smoke test, while transport and database runtime verification remain outstanding.

## Verification commands

From `backend/`: `.venv/Scripts/python -m pytest -q`, `.venv/Scripts/ruff check app tests --ignore B008,E501,UP035`, and `.venv/Scripts/python -m mypy app`.

From `frontend/`: `npm test -- --run`, `npm run typecheck`, `npm run lint`, and `npm run build`.

From `connectors/demo_mcp/`: run `pytest test_separation.py test_mcp_contract.py`; run database initialization tests only with a running initialized MySQL source.

Finally, from the root with configured secrets: `docker compose build` and `docker compose up -d`, then verify `/health`, source discovery, schema discovery, and a typed analytics request for two applications with different schemas.
