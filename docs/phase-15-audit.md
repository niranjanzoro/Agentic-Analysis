# Phase 15: Architecture and zero-hardcoding audit

## Value classification and findings

| Finding | Classification | Decision |
|---|---|---|
| Demonstration database/schema/entity/field names in `demo-data/`, connector fixtures, and backend/frontend test fixtures | B — demonstration/test fixtures | Kept isolated from reusable agents and UI. Demo-only Compose services and source IDs are documented as demonstration deployment configuration. |
| Example domains and identifiers in `docs/`, `outputs/architecture-plan.md`, and `backend/evaluation/fixtures/` | C — documentation/examples and B — benchmark fixtures | Kept as examples/expected fixture values; never consumed as agent mappings. |
| SQL compiler templates and result aliases (`metric_value`, generated `dimension_n`) | A — generic query implementation | Kept as domain-neutral SQL compilation structure. Entity and field identifiers always come from validated runtime schema references. |
| Visualization rules based on runtime types, roles, cardinality, and temporal metadata | A — generic algorithm | Kept because they do not inspect application, entity, or field names. Renderer marks are now extensible; unknown marks safely fall back to a data table unless a trusted renderer is registered. |
| MySQL host/port/database/user/password fields in the backend API settings | D — accidental coupling | Removed. The API reaches databases through configured MCP endpoints and does not open MySQL connections. |
| Frontend's implicit local API URL | D — environment-specific accidental default | Removed from source. `VITE_API_BASE_URL` is deployment configuration; an empty value uses same-origin routing. |
| MySQL driver, dialect, host, port, and schema list in the demonstration connector | A/B — provider-specific adapter and demo deployment config | Kept at the MySQL connector boundary, not in analytics agents. `SOURCE_ACCESS_PROVIDER` now selects a `SourceAccess` implementation by trusted `module:Class` configuration. |
| MCP endpoints, service ports, CORS origins, and row/time limits | A — deployment configuration | Remain environment-configured in `.env.example` and Compose; the checked-in file contains no populated credentials. |
| Identity, speech, secret-provider names and authorization policies | A — replaceable provider/configuration | Provider references and policies are configuration-driven. No role/application authorization branches were found in core. |
| Language-model provider | A — replaceable provider/configuration | Added a configured `LanguageModelProvider` loader; agents continue to depend on the protocol. |

The repository audit searches were run over source, deployment, docs, and fixtures while excluding
generated dependencies/build output. No hard-coded credentials, API keys, model vendor/model IDs,
or schema-specific application branches remain in reusable analytics or frontend code. Synthetic
credentials in security tests are test-only values.

## Extensibility verification

| Question | Result | Evidence / extension seam |
|---|---|---|
| Add an MCP application without changing core agents? | Yes | Registered applications, capabilities, schema, relationships, and query dialect are discovered at runtime. Add the source to MCP/deployment configuration. |
| Analyze a completely different schema? | Yes | The same query pipeline is exercised against four unrelated runtime schemas; result columns and visualization encodings are runtime-derived. |
| Add a database provider? | Yes | Implement connector `SourceAccess`, select it with `SOURCE_ACCESS_PROVIDER`, and expose the shared MCP contract. The analytics service remains MCP-facing. |
| Add an LLM provider? | Yes | Implement `LanguageModelProvider` and configure `LANGUAGE_MODEL_PROVIDER`; intent, schema, SQL-plan, conversation, and root-cause agents are injected with the interface. |
| Add an STT provider? | Yes | Implement `SpeechToTextProvider` and set its configured provider path/options. |
| Add a visualization? | Yes | Add a trusted frontend renderer through `registerVisualizationRenderer`; selectors can be replaced/injected, and open visualization marks pass through the shared contract. No runtime/LLM code is evaluated. |
| Change authorization without editing agents? | Yes | Change policy configuration; the SQL validation boundary asks the generic authorization provider before execution. |
| Render dashboards for unknown datasets? | Yes | `DashboardSpec` references artifact/result IDs and generic visualization specs; widgets resolve data by runtime artifact IDs. |
| Run root-cause analysis on an unknown domain? | Yes | Candidate dimensions are discovered from field semantic/data types and relationship metadata; tests cover multiple unrelated schemas. |

## Runtime composition note

Phase 16 wires the typed-request handler through `AnalyticsRequestOrchestrator` and supplies a
replaceable configured Ollama language-model adapter and development authentication adapter.
Deployment still supplies local secrets, authorization policy, endpoints, and provider options.
Runtime and live-stack verification status is recorded in [Phase 16](phase-16-integration.md).

Run backend tests from `backend/`, connector contract tests from `connectors/demo_mcp/`, and the
frontend build/test/lint commands from `frontend/`.
