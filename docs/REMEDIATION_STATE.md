# Remediation State — Comprehensive Audit (N01–N15)

Last updated: 2026-12-02 (Phases 1–6 Complete)

## Final Verification Results
- **Backend tests** (`backend/`, `py -3.13 -m pytest -q`): **189 passed** (3.69s) — `VERIFIED-BY-TEST` (unit & mocked-integration, including durable restart & login throttle tests).
- **Connector tests** (`connectors/demo_mcp/`, `py -3.13 -m pytest -q`): **36 passed, 2 failed, 1 skipped** — `VERIFIED-BY-TEST`:
  - `test_mcp_auth.py`: **15 passed** (includes new `JtiReplayCache` fail-closed capacity & multi-worker guard tests).
  - Pre-existing failures (unchanged): `test_mcp_contract.py::test_core_source_does_not_contain_demo_object_identifiers` and `test_separation.py::test_core_has_no_demo_schema_literals` (`local_accounts` `'accounts'` substring and `'opportunities'` comment in `local_analytics.py`).
  - Skipped: `test_database_initialization.py`.
- **Live CRM + Backend Integration** (`demonstration-crm` on `8090` + `uvicorn` on `8000` + MySQL `3306`):
  - `/health` (`ok`), `/data/demonstration-crm/applications` (`demo_crm`), `/schema` (`4` objects, `accounts`), `POST /query` (`SELECT COUNT(*)`: `{"cnt":4}`), write-query rejection (`DROP TABLE`: HTTP `422`) — `VERIFIED-BY-TEST`.
  - ERP & HRMS connectors: `NOT RUN` (out of scope).
- **Frontend checks** (`frontend/`):
  - `npm test`: **14 passed** across 5 test files (`contracts.test.ts` 3, `ApplicationPicker.test.tsx` 2, `VisualizationView.test.tsx` 4, `DashboardView.test.tsx` 1, `App.resilience.test.tsx` 4) — `VERIFIED-BY-TEST`.
  - `npm run typecheck` (`tsc --noEmit`), `npm run lint` (`eslint .`), `npm run build` (`vite build`): **passed** — `VERIFIED-BY-TEST`.

## Findings Status (N01–N15)
| ID | Severity | Status | Summary of Fix |
| --- | --- | --- | --- |
| N01 | CRITICAL | DONE | Cleared `MYSQL_PASSWORD` in tracked `.env.example` (rotate exposed local/ZIP secrets on your machine). |
| N02 | CRITICAL | DONE | Removed hard-coded `"local-dev-session-signing-key-32b!"` fallback in `dependencies.py`; added `LOCAL_AUTH_SECRET` and fail-closed HTTP 503 when missing/`<32` chars. |
| N03 | CRITICAL | DONE | Added `__APP_BUILD_ID__` in `vite.config.ts` rendered in sidebar; added port-conflict/duplicate-listener guard in `run_project.bat`. |
| N04 | CRITICAL | DONE | Aligned `.env.example` to local `127.0.0.1` ports (`8090/8092/8093`) and `MCP_ALLOWED_HOSTS`; separated Docker config into `.env.docker.example`. |
| N05 | HIGH | DONE | Consolidated Bearer token to `sessionStorage` (`apiClient.ts`), migrated/removed legacy `localStorage` tokens, and added automatic `401` sign-out. |
| N06 | HIGH | DONE | Switched `discoverApplications()` to `Promise.allSettled`; healthy sources stay available with a partial-failure alert if another server fails. |
| N07 | HIGH | DONE | Defaulted `persistence_provider` to `SQLAlchemyPersistenceProvider` (`sqlite:///./analytics_state.db`), refused `InMemoryPersistenceProvider` in production, and wired `_accounts_persistence` to `load_persistence_provider`. |
| N08 | HIGH | DONE | Added bounded `LoginRateLimiter` (5 failures / 15-min window per IP+account, HTTP `429` + `Retry-After`) in `security_limits.py` and `routes.py`. |
| N09 | HIGH | DONE | Fixed `JtiReplayCache.check_and_record()` to fail closed at capacity without evicting unexpired `jti`s, and added `WEB_CONCURRENCY`/`UVICORN_WORKERS` > 1 startup guard. |
| N10 | HIGH | DONE | Updated `run_project.bat` to probe Python `3.13 -> 3.12 -> 3.11 -> python`, check `node`/`npm`/`node_modules`, and support `--crm-only`. |
| N11 | HIGH | DONE | Extracted `frontend/src/apiClient.ts` and `frontend/src/payloadUtils.ts` from `App.tsx`. |
| N12 | HIGH | DONE | Expanded Vitest unit/mocked-integration suite (`App.resilience.test.tsx`); browser E2E (`@playwright/test`) not installed (no external package added). |
| N13 | MEDIUM | DONE | Added `id`, `aria-controls="auth-tabpanel"`, `role="tabpanel"`, `aria-labelledby`, roving `tabIndex`, and `ArrowLeft`/`ArrowRight`/`Home`/`End` keyboard navigation in `AuthPage.tsx`. |
| N14 | MEDIUM | DONE | Clamped `gridColumn` and `gridRow` to `grid_columns` in `DashboardView.tsx` and added `@media (max-width: 900px)` single-column stack in `dashboard.css`. |
| N15 | MEDIUM | DONE | Added `AbortController` 15s timeout, unmount/re-request cancellation, and sequence guard (`discoverySeqRef`) in `apiClient.ts` and `App.tsx`. |
