# Shared contracts

This directory is the language-neutral contract boundary. Backend and frontend contract definitions must remain versioned and source-neutral. Python and TypeScript representations currently live with their respective applications; a later contract-generation step can be added without coupling the runtime foundation to a provider or data source.

Phase 4 conversation-state structure is published in `agent-state.schema.json`; its Python validation models live in `backend/app/contracts/agents.py`.

Phase 5 semantic-plan and validated-query contracts are defined in `backend/app/contracts/query_plan.py`; the semantic-plan shape is published in `query-plan.schema.json`. MCP application descriptors may advertise a `query_dialect`; SQL syntax generation and parsing use this runtime metadata rather than a core default.

Phase 6 normalized execution results use `backend/app/contracts/query_result.py` and `query-result.schema.json`. The MCP result input can vary by source; the execution service normalizes field names and row encodings without fixed domain assumptions.

Phase 7 pairs that result with a renderer-neutral `VisualizationSpec`. The selector uses returned column descriptors, observed result values/cardinality, discovered field metadata, the validated semantic plan, and semantic intent. The frontend consumes result field references and encodings from the spec; it does not inspect source schemas or pick chart types.

Phase 8 dashboards use `backend/app/contracts/dashboard.py` and `dashboard-spec.schema.json`. Widgets refer to analytics artifact IDs and returned field IDs, carry the validated visualization spec and safe semantic display metadata, and use a generic validated grid. `dashboard-result.schema.json` describes the dashboard plus the artifact map the frontend supplies to the generic renderer. Executable code and unknown widget properties are rejected.

Phase 9 multi-turn analytics uses `ConversationQueryState` in `backend/app/contracts/agents.py` and `ConversationalAnalyticsEngine` in `backend/app/agents/conversational_analytics.py`. Refinements are typed semantic patches merged into structured state before the existing analytics pipeline runs. See `docs/phase-9-conversation.md` for lifecycle and supported behavior.

Phase 10 evidence-based root-cause analysis uses `backend/app/contracts/root_cause.py` and `backend/app/agents/root_cause_analysis.py`. It compares two user-defined cohorts, discovers dimensions from current metadata and relationships, executes paired evidence queries, ranks measured associations, and separates observed values from interpretation and recommendation. Shared request/result contracts are `root-cause-request.schema.json` and `root-cause-analysis.schema.json`; causation is explicitly not established. See `docs/phase-10-root-cause.md`.

Phase 11 voice support uses the replaceable `SpeechToTextProvider` and `TextToSpeechProvider` protocols from `backend/app/providers/interfaces.py`. Voice transcription and typed input share `UserRequestService.submit_text`; voice does not branch into its own analytics path. Provider classes and secret options are deployment-configured. See `docs/phase-11-voice.md`.

Visualization `mark` and `task` values are open semantic strings. The frontend only renders built-in
generic views or explicitly registered trusted visualization renderers; unregistered marks display
the generic result table. Runtime payloads cannot supply executable renderer code.

Phase 12 security uses generic User, Role, Permission, Action, Resource, and Policy contracts in `backend/app/contracts/security.py`, published in `security.schema.json`. A configurable authentication provider establishes identity; deny-by-default policy evaluation is enforced on API routes before MCP service calls and is available as the query validator's `AuthorizationProvider`. Decisions are audited. See `docs/phase-12-security.md`.
