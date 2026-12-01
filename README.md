# Agentic Analytics Platform Foundation

Application-independent project foundation using Python/FastAPI, React/TypeScript, MySQL, and Docker Compose. Demonstration data and MCP access are documented in [demo-data/README.md](demo-data/README.md), [connectors/demo_mcp/README.md](connectors/demo_mcp/README.md), and [docs/mcp-data-access.md](docs/mcp-data-access.md).

## Run locally

1. Copy `.env.example` to `.env` and set local development values for `MYSQL_PASSWORD`, `MYSQL_ROOT_PASSWORD`, and `DEV_AUTH_TOKEN`.
2. Run `docker compose up --build`. The first startup also downloads the model configured by `OLLAMA_MODEL` and initializes demo SQL only for a fresh MySQL volume.
3. Open the configured frontend port, enter the development token, select a discovered source, and send an analytical request. Visit `/health` on the configured API port for service status.

The API route delegates to services through FastAPI dependency injection. Demo connectors are separate from the API/core and reflect source metadata at runtime. No source-specific logic is implemented in the reusable core. Configuration values are supplied through environment variables.

Phase 4 agents and Phase 5 semantic planning, SQL generation, validation, and MCP pipeline are described in [Phase 4](docs/phase-4-agents.md) and [Phase 5](docs/phase-5-sql-agents.md) documentation.

Phase 6 generic query execution, result normalization, timeout, row limits, and audit behavior are described in [Phase 6](docs/phase-6-execution.md).

Phase 15's repository-wide hard-coding audit, value classifications, and extensibility verification are documented in [Phase 15](docs/phase-15-audit.md). The language-model adapter is selected with `LANGUAGE_MODEL_PROVIDER`; connector data access is selected with `SOURCE_ACCESS_PROVIDER`; the frontend API origin uses `VITE_API_BASE_URL`.

Phase 16's runtime composition, end-to-end coverage, local provider setup, and infrastructure verification limitations are documented in [Phase 16](docs/phase-16-integration.md).

## Checks

Backend (from `backend/`): `pytest`, `ruff check .`, `mypy app`  
Frontend (from `frontend/`): `npm test`, `npm run typecheck`, `npm run lint`, `npm run build`  
Database integration: from `connectors/demo_mcp/`, run `pytest` after MySQL initialization.  
Containers: `docker compose build` and `docker compose up --build`
