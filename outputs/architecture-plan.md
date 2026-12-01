# Agentic Analytics Platform for Enterprise Applications Using MCP and Multi-Agent AI

## Architecture and design plan

**Status:** Architecture proposal  
**Scope:** Research-grade, application-independent analytics platform  
**Implementation code:** None

---

## 1. Architectural goals and invariants

The platform accepts natural-language or voice questions, discovers available enterprise data capabilities at runtime, plans and validates analytics queries, executes them through MCP-connected systems, and returns explanations, visualizations, dashboards, and follow-up insights.

### Required invariants

1. **Application independence:** Core orchestration and analytics agents have no branches based on application, database, schema, table, column, or business-domain names.
2. **Runtime discovery:** Data structures and available operations come from MCP resources/tools, database introspection, registered semantic metadata, and deployment configuration.
3. **No invented schema:** The planner may only reference discovered and authorized metadata. Missing metadata produces a clarification or capability request, never a guessed table or field.
4. **Policy before execution:** Authorization and query safety checks run against the resolved plan and execution context before a query can reach a data source.
5. **Provider independence:** LLM, speech, MCP, database, visualization, authorization, and persistence implementations are selected through interfaces and configuration.
6. **Bounded agents:** Agents exchange versioned, typed contracts and explicit artifacts. They do not call one another through hidden, fixed agent-to-agent dependencies.
7. **Traceability:** Every answer can be traced to the user request, discovered metadata version, plan, policy decision, executed operation, result provenance, and transformations.
8. **Fail closed:** If policy, metadata freshness, query validation, or execution identity cannot be established, execution does not proceed.
9. **Data minimization:** Sensitive values are not sent to an LLM or speech provider unless policy explicitly permits the use and the required controls are in place.
10. **New application onboarding:** Adding an application means registering a connector/capability set and its metadata/policies; it must not require edits to core analytics agents.

### Non-goals

- Defining one universal enterprise schema.
- Assuming all systems expose SQL or relational data.
- Treating an LLM as an authorization or query-safety boundary.
- Promising that arbitrary natural-language requests can be answered when metadata or permissions are insufficient.
- Tying visual encodings to specific business entities.

---

## 2. Architecture overview

The system is organized into independently replaceable layers:

- **Experience layer:** Web client, voice capture/playback, conversational session, dashboard and chart interaction.
- **API and session layer:** Authentication context, request validation, streaming, session state, rate limits, and API versioning.
- **Orchestration layer:** Workflow/state-machine execution, agent selection, artifact routing, cancellation, retries, budgets, and observability.
- **Analytics reasoning layer:** Intent interpretation, context resolution, schema discovery, semantic planning, query generation, validation, result analysis, visualization selection, insight generation, and response composition.
- **Capability and metadata layer:** MCP registry, connector capability declarations, schema catalog, semantic metadata, freshness, lineage, and policy references.
- **Execution and integration layer:** MCP client adapters, MCP servers, database/query adapters, application APIs, speech providers, and provider adapters.
- **Cross-cutting control plane:** Identity, authorization, policy evaluation, secrets/configuration, audit, persistence, telemetry, and governance.

The control plane is authoritative for identities, policies, provider settings, and connector registration. The analytics plane consumes scoped, versioned views of those records.

### Request lifecycle

1. User submits text or audio with a conversation/session reference.
2. API authenticates the caller, applies request limits, and creates a trace.
3. Input processing transcribes audio when needed and normalizes language, locale, and modality metadata.
4. Orchestrator creates a typed workflow state and invokes registered agent capabilities.
5. Intent/context agents resolve the question, scope, time range, units, and ambiguities.
6. Discovery obtains candidate resources, tools, schemas, semantic definitions, freshness, and policy constraints from registered sources.
7. Semantic planning constructs a metadata-grounded plan with explicit measures, dimensions, filters, joins/relationships, assumptions, and provenance.
8. Authorization evaluates both the requested operation and the resolved plan against the user, tenant, data scope, and purpose.
9. SQL/query generation creates a dialect- and capability-aware query artifact (or invokes an alternative analytical tool when SQL is unsupported).
10. Independent validators check references, policy, complexity, parameterization, row limits, and execution mode.
11. Query execution occurs through an authorized MCP capability with scoped credentials and resource budgets.
12. Result analysis checks quality and computes supported summaries, comparisons, anomalies, and candidate explanations.
13. Visualization planning selects a chart/table/other presentation from result shape, task, accessibility requirements, and registered renderer capabilities.
14. Dashboard planning composes authorized, related analytical artifacts; dashboards remain versioned and refresh under policy.
15. Response composition explains results, limitations, provenance, and safe follow-up options. Optional text-to-speech renders the response.
16. Artifacts, decisions, and audit events are persisted according to retention and data-governance policy.

---

## 3. Component diagram

```mermaid
flowchart TD
    U[User: text or voice] --> UX[Web / Voice Experience]
    UX --> API[Versioned API Gateway]
    API --> IAM[Identity and Policy Context]
    API --> ORCH[Agent Orchestrator / Workflow Engine]

    ORCH --> IN[Input and Intent Agents]
    ORCH --> CTX[Context Resolution Agent]
    ORCH --> DISC[Metadata Discovery Agent]
    DISC --> REG[Capability and MCP Registry]
    DISC --> CAT[Schema and Semantic Catalog]

    ORCH --> PLAN[Semantic Planning Agent]
    PLAN --> AUTH[Authorization Policy Service]
    PLAN --> GEN[Query Generation Agent]
    GEN --> VAL[Independent Validation Pipeline]
    VAL --> EXEC[Execution Broker]
    EXEC --> MCPC[MCP Client Abstraction]
    MCPC --> MCP[MCP Servers / Connectors]
    MCP --> SYS[Discovered Enterprise Data Capabilities]

    EXEC --> RES[Result Analysis Agent]
    RES --> VIZ[Visualization Planner]
    VIZ --> DASH[Dashboard Composer]
    VIZ --> RENDER[Registered Renderer Plugins]
    RES --> INS[Insight and Recommendation Agent]

    IN --> LLM[LLM Provider Interface]
    CTX --> LLM
    PLAN --> LLM
    GEN --> LLM
    RES --> LLM
    INS --> LLM

    ORCH --> STORE[Conversation / Artifact Persistence]
    ORCH --> AUDIT[Audit, Lineage, Telemetry]
    API --> SPEECH[STT / TTS Interfaces]
    ORCH --> CFG[Configuration and Secrets Services]
```

The diagram shows logical services. A deployment may combine them into fewer processes or split them further. Such deployment choices must not alter the contracts or introduce application-specific branching in the core.

---

## 4. Agent architecture

### 4.1 Agent execution model

Agents are capability providers invoked by the orchestrator through a registry. Each agent declares:

- Stable capability identifier and semantic version.
- Input and output contract versions.
- Required context scopes and permissions.
- Tool/capability dependencies expressed as interface requirements.
- Data classification allowed in prompts and outputs.
- Timeout, retry, and token/compute budgets.
- Whether it is deterministic, model-assisted, or external-tool-backed.
- Human-review or confirmation requirements, if any.

The orchestrator owns sequencing, state transitions, cancellation, retries, budgets, and error recovery. Agents return typed artifacts and evidence; they do not directly invoke a named downstream agent. The orchestrator selects the next capability based on workflow state and registered capability declarations.

### 4.2 Reference agent capabilities

| Capability | Responsibility | Must not assume |
|---|---|---|
| Input normalizer | Normalize text/audio transcript and locale metadata | A language, speech provider, or enterprise vocabulary |
| Intent interpreter | Extract analytical task, entities as unresolved concepts, measures, filters, time intent, output preference | A fixed list of business entities or intents |
| Context resolver | Use conversation and user-provided context to resolve references and ambiguities | Hidden access to prior data or unrestricted session history |
| Metadata discovery | Search registered resources, tools, schemas, semantic definitions, policies, and freshness | Fixed server names or schema names |
| Semantic planner | Translate intent into a logical analytical plan grounded in discovered metadata | Fixed joins, measures, or business rules |
| Query generator | Compile a validated logical plan for a selected capability/dialect | One database dialect or query template |
| Query validator | Independently verify references, policy constraints, query shape, and resource limits | Trust in the generator or LLM |
| Result analyst | Summarize returned data, compute supported comparisons, flag quality limits | Domain-specific causal claims |
| Visualization planner | Choose an appropriate renderer and encodings from data shape and task | Table-to-chart mappings |
| Dashboard composer | Arrange authorized artifacts and dependencies into a refreshable dashboard | A fixed dashboard layout or application |
| Root-cause analyst | Generate candidate explanations and identify evidence needed to test them | Causality from correlation or domain rules not in metadata |
| Recommendation analyst | Suggest evidence-grounded next actions with confidence and constraints | Business policy or action authority not explicitly supplied |
| Response composer | Produce answer with caveats, provenance, and useful follow-ups | Unsupported claims or invisible data access |

A deployment can add or replace agents by registering a compatible capability. Agents may use different model providers or no LLM, provided they satisfy the contract and policy requirements.

### 4.3 Workflow states

A workflow uses explicit states such as: received, normalized, intent-resolved, clarification-required, metadata-resolved, planned, authorized, validated, executing, analyzed, visualized, composed, completed, denied, failed, cancelled. State transitions are validated centrally. A denied or failed transition cannot be bypassed by an agent.

---

## 5. MCP architecture

### 5.1 Roles

- **MCP client interface:** Core-facing abstraction for discovery and invocation. Handles protocol negotiation, server identity, timeouts, pagination, content limits, and error normalization.
- **MCP server:** Exposes resources, tools, and prompts/capabilities to clients. A server may front a database, business application API, file system, or other permitted source.
- **Connector adapter:** Optional deployment-side adapter when a source lacks native MCP. It converts source operations to MCP capabilities without leaking source-specific logic into core agents.
- **Registry:** Stores configured server endpoints/identities, trust status, supported protocol/capabilities, health, and ownership. Endpoint details and credentials are deployment configuration, never source constants in core.
- **Execution broker:** The only route for data-affecting tool calls. It binds the authorized principal, approved plan, scoped credentials, limits, and audit trace to the MCP invocation.

### 5.2 Discovery and execution

At connection time, the registry obtains or refreshes declared capabilities and metadata. At request time, discovery is scoped to the authenticated tenant, user policy, and task. The client treats server-provided names and descriptions as untrusted metadata: they may identify capabilities but cannot override system policy, instruction hierarchy, or authorization decisions.

Every invocation records server identity, capability identity/version, argument schema, policy decision, principal scope, timing, result classification, and correlation ID. Tool results are size-limited, typed, classified, and sanitized before they reach agents.

### 5.3 MCP trust model

MCP metadata and returned content are data, not instructions. Tool descriptions cannot authorize themselves. The platform validates server identity and transport configuration, scopes credentials per operation, constrains egress, redacts secrets, and prevents one tenant's server metadata or results from entering another tenant's context. Untrusted content is separated from system and developer instructions.

---

## 6. Metadata architecture

Metadata is the runtime source of truth for what can be queried and how safely. The catalog composes information from MCP discovery, source introspection, administrator configuration, and governed semantic definitions.

### Metadata classes

1. **Connectivity metadata:** Server identity, protocol/capability versions, health, ownership, region, and configured endpoint reference.
2. **Capability metadata:** Tool/resource IDs, descriptions, input/output schemas, read/write classification, constraints, supported operations, pagination, and idempotency.
3. **Structural metadata:** Namespaced objects, fields, types, nullability, keys/relationships when actually discovered, sensitivity classification, and source lineage.
4. **Semantic metadata:** Governed concept labels, descriptions, synonyms, units, time roles, aggregation rules, allowed dimensions, relationship confidence, and provenance.
5. **Operational metadata:** Freshness, statistics, quality indicators, query cost estimates, retention, and known limitations.
6. **Policy metadata:** Access grants, row/column restrictions, masking, purpose constraints, and permitted operations.
7. **Visualization metadata:** Renderer capabilities and supported encodings; no table-specific preferences.
8. **Version/provenance metadata:** Source, retrieval time, version/hash, approval state, and expiry.

### Catalog behavior

- Store metadata under opaque, namespaced identifiers; do not parse business meaning from identifier strings.
- Preserve original source identity and provenance.
- Record confidence and origin for inferred relationships or synonyms; inferred metadata is not equivalent to approved metadata.
- Apply tenant and principal scoping at lookup time.
- Support freshness thresholds, refresh events, invalidation, and schema-change detection.
- Resolve conflicting definitions through explicit governance/precedence rules, not agent guesswork.
- Keep semantic metadata optional: without it, structural analysis may still be possible, but ambiguous concepts require clarification.
- Never infer a join solely because two fields have similar names. Relationships must be discovered, declared, or explicitly confirmed and then policy-checked.

---

## 7. Semantic layer

The semantic layer maps user language to governed, discovered concepts and then to source-level metadata references. It is an abstraction over sources, not a fixed enterprise data model.

### Logical plan

The semantic planner emits a source-neutral plan containing:

- Requested analytical operation (for example, aggregation, comparison, trend, distribution, ranking, or supported anomaly analysis).
- Resolved concepts and their metadata references.
- Measures, dimensions, filters, time window, grain, and units.
- Relationship/path evidence and confidence.
- Aggregation and null-handling rules.
- Authorization and data-classification requirements.
- Expected output shape and estimated cost.
- Assumptions, unresolved ambiguities, and provenance.

A plan is executable only when all required references resolve to current metadata and the policy service permits its operation. Otherwise it requests clarification, returns an explanation, or offers a metadata/capability onboarding path.

### Semantic mapping and governance

Mappings are supplied by source metadata, governed configuration, or an authorized metadata-curation workflow. Each mapping records owner, version, status, effective interval, and source references. Users may provide local terminology in a conversation, but such language is scoped to the session unless explicitly persisted and approved.

Business rules are first-class, versioned policy/semantic artifacts with an owner and evaluation strategy. They are not embedded in prompts or agent code. The system distinguishes a descriptive convention from an enforceable rule.

---

## 8. Database and execution architecture

### Database abstraction

Core agents operate on metadata and logical plans, not database connections. A database/query capability declares:

- Supported operations and query language/dialect identifier.
- Parameterization and result typing behavior.
- Transaction/read consistency behavior.
- Limits, pagination, timeout, and cancellation support.
- Cost estimation or explain support, when available.
- Credential delegation and row/column enforcement properties.

The query compiler is selected by capability/dialect registration. If no compatible compiler or safe operation is available, the workflow must not fall back to a schema-specific SQL template.

### Query security pipeline

1. Resolve every object and field against the current scoped catalog.
2. Bind user values as parameters; never splice user text into executable SQL.
3. Enforce read-only or explicitly authorized operation mode.
4. Parse the query using a dialect-aware parser where available.
5. Compare the parsed operation to the approved logical plan.
6. Apply policy constraints, row/column filtering, masking, and purpose limits.
7. Enforce row, byte, time, concurrency, and cost budgets.
8. Require an execution identity with least privilege and short-lived credentials.
9. Execute through the broker and record immutable audit facts.
10. Validate result shape and classification before analysis or persistence.

LLM-generated SQL is untrusted input. Validation is independent of the model and is not replaced by prompt instructions. For non-SQL sources, equivalent validators inspect operation schemas, arguments, policy and resource limits.

---

## 9. API architecture

Expose a versioned API independent of any source or provider:

- **Analytics request:** text or audio reference, session ID, locale, requested response modalities, and optional user-supplied constraints.
- **Workflow stream:** status updates, clarification prompts, progress, and completion events.
- **Conversation API:** scoped turns, approved context, and explicit forget/retention operations.
- **Metadata/capability API:** authorized discovery and administrative registration/refresh.
- **Artifact API:** retrieve result, chart specification, dashboard, provenance, and export under policy.
- **Feedback API:** corrections, answer quality, and governed metadata feedback.
- **Administration API:** connector lifecycle, provider configuration references, policy binding, and audit access.

Use OpenAPI/JSON Schema or an equivalent contract format, schema versioning, idempotency keys, correlation IDs, pagination, and standard error envelopes. Streaming may use SSE or WebSocket behind an interface; transport choice is configuration/deployment-level. API responses must not reveal inaccessible schema names or data.

---

## 10. Frontend architecture

The frontend is source-agnostic and renders typed artifacts:

- Text composer and optional microphone controls.
- Conversation timeline with clarification, progress, and provenance affordances.
- Result table and accessible chart renderer selected from a renderer registry.
- Dashboard canvas driven by a dashboard specification, not a fixed business layout.
- Follow-up question and filter controls derived from available metadata and policy.
- Source/freshness/limitation disclosures appropriate to the user's permissions.
- Feedback and correction workflow.
- Accessibility support for keyboard, screen readers, contrast, and non-visual chart summaries.

A renderer declares supported chart grammar, data types, accessibility support, and version. The visualization planner returns a renderer-neutral visualization specification plus a requested renderer capability. The client can substitute an accessible table or textual summary if a renderer is unavailable.

---

## 11. Security architecture

### Identity and authorization

- Authenticate users and services through a pluggable identity interface.
- Carry tenant, principal, purpose, and delegated scope as explicit, signed context.
- Evaluate policy for metadata discovery, query planning, execution, result fields, persistence, export, and follow-up actions.
- Apply row/column restrictions at the source where possible and independently at the platform boundary where necessary.
- Treat roles and groups as identity-provider claims/policy inputs, not hard-coded branches in analytics logic.
- Re-authorize persisted artifacts at access time; possession of an artifact ID is not authorization.

### Secrets and data protection

- Store secret references in configuration; resolve secrets through a secrets-provider abstraction.
- Do not log credentials, raw audio, or unrestricted query results.
- Encrypt transport and persisted sensitive data; define tenant-scoped keys and retention by policy.
- Redact or tokenize sensitive content before sending it to LLM/STT/TTS providers when required.
- Provide configurable data residency and provider-allowlist policy.

### LLM and agent safety

- Treat model outputs as proposals, never as permission grants or executable authority.
- Use structured output schemas and validate them.
- Separate trusted instructions, user content, tool metadata, and tool results.
- Defend against prompt injection from MCP descriptions, database content, and documents.
- Limit agent tool access to declared capabilities; apply per-agent budgets and timeouts.
- Require human approval for configured high-impact operations; default analytics execution is read-only.

### Audit and incident response

Record who requested what, what metadata was consulted, which policy version decided, which capability executed, what data classification was returned, and which artifacts were produced. Audit payloads should favor references/hashes and decisions over duplicating sensitive data. Define alerting, revocation, connector disablement, and credential rotation procedures.

---

## 12. Configuration architecture

Configuration is typed, validated, layered, and external to reusable code:

- **Platform configuration:** API limits, workflow budgets, retention defaults, supported contract versions.
- **Provider configuration:** Provider implementation ID, model/deployment identifier, endpoint/region where applicable, feature flags, and secret reference.
- **MCP configuration:** Server identity, endpoint reference, trust roots, permitted capabilities, tenant binding, and refresh policy.
- **Semantic configuration:** Governed mappings, glossary entries, units, relationship declarations, and owners.
- **Policy configuration:** Authorization rules, classifications, masking, retention, purpose, and approval requirements.
- **Rendering configuration:** Available renderer plugins and policy constraints.
- **Environment configuration:** Deployment-specific networking and operational values.

Precedence is explicit: secure platform defaults, deployment config, tenant config, and authorized session overrides. Secrets are references, not literal values. Configuration is validated at startup and on update; invalid or incompatible configuration fails closed. Runtime overrides are typed, scoped, audited, and cannot disable mandatory validation or authorization.

---

## 13. Folder structure

The structure below is a logical modular-monolith or service-repository layout. It contains interface and domain boundaries; the exact physical split may evolve.

```text
/
├── apps/
│   ├── api/
│   ├── web/
│   └── worker/
├── core/
│   ├── orchestration/
│   ├── workflow/
│   ├── contracts/
│   ├── metadata/
│   ├── semantics/
│   ├── policy/
│   ├── query-planning/
│   ├── validation/
│   ├── result-analysis/
│   ├── visualization-planning/
│   └── observability/
├── agents/
│   ├── capability-registry/
│   ├── input/
│   ├── intent/
│   ├── context/
│   ├── discovery/
│   ├── semantic-planning/
│   ├── query-generation/
│   ├── result-analysis/
│   ├── insights/
│   └── response/
├── adapters/
│   ├── llm/
│   ├── mcp-client/
│   ├── mcp-server/
│   ├── database/
│   ├── speech/
│   ├── visualization/
│   ├── authorization/
│   └── persistence/
├── control-plane/
│   ├── configuration/
│   ├── secrets/
│   ├── identity/
│   ├── connector-registry/
│   └── governance/
├── contracts/
│   ├── api/
│   ├── agent/
│   ├── metadata/
│   ├── mcp/
│   └── artifacts/
├── migrations/
├── docs/
│   ├── architecture/
│   ├── threat-model/
│   └── onboarding/
├── tests/
│   ├── contract/
│   ├── conformance/
│   ├── security/
│   ├── integration/
│   ├── property/
│   └── evaluation/
└── deployment/
    ├── templates/
    └── policy-bundles/
```

No application connector, schema fixture, or provider implementation belongs in the reusable core. Example connectors belong in separate adapter packages or test fixtures and must not become implicit platform defaults.

---

## 14. Data contracts

Contracts are versioned, typed, and provider-neutral. They should use a schema mechanism such as JSON Schema, Protobuf, or equivalent, selected during implementation.

### 14.1 Analytics request

Fields: request ID, session reference, text or audio input reference, locale, modality preferences, user-supplied constraints, and client context. Authentication/tenant identity is injected by trusted middleware, never accepted from an untrusted request body as authoritative.

### 14.2 Workflow context

Fields: trace ID, principal and tenant references, purpose, policy version, allowed data classifications, budget, deadline, locale, approved conversation context references, and cancellation signal.

### 14.3 Metadata object

Fields: opaque qualified ID, object kind, display labels, structural type, capability reference, source reference, classification, discovered attributes, provenance, confidence, version/hash, freshness timestamp, and expiry.

### 14.4 Semantic concept

Fields: concept ID, display label, descriptions/synonyms, mapping references, units, aggregation semantics, time role, allowed operations, relationship declarations, owner, approval state, effective dates, and provenance.

### 14.5 Logical analytical plan

Fields: operation, selected capability, measures, dimensions, filters, grain, time window, relationship paths, expected output schema, cost estimate, assumptions, unresolved ambiguity list, authorization requirements, and metadata/policy versions.

### 14.6 Query artifact

Fields: language/dialect identifier, parameterized statement or typed operation, parameter descriptors and protected values, references to source metadata, plan hash, validator results, limits, and expiry. Sensitive parameter values are not copied into logs.

### 14.7 Policy decision

Fields: decision ID, allow/deny/obligations, principal scope, purpose, resource/action references, filters/masks, policy version, expiry, and reason code safe for the caller.

### 14.8 Result artifact

Fields: opaque artifact ID, typed columns/fields, rows or secure result reference, units, classifications, lineage, source freshness, quality indicators, truncation state, and retention policy.

### 14.9 Visualization specification

Fields: visualization task, renderer-neutral mark/encoding, field references, aggregation already applied, accessibility text, alternatives/fallback, data artifact reference, and rationale grounded in result shape and user intent.

### 14.10 Dashboard specification

Fields: dashboard ID/version, title, layout, panels, artifact/query references, refresh dependencies, filter contract, access policy reference, and lineage. It must not embed credentials or bypass per-panel authorization.

### 14.11 Insight/recommendation

Fields: statement, evidence references, method, confidence/calibration, limitations, causal status (observed, inferred, tested), recommendation constraints, and required human/action approval.

---

## 15. Agent contracts

Every agent implements a common invocation envelope:

- Agent capability ID and version.
- Correlation/trace ID and idempotency key.
- Typed input artifact references.
- Scoped workflow context and permissions.
- Deadline, token/compute budget, and cancellation signal.
- Output artifact(s) with schema version and provenance.
- Structured status: success, clarification, unsupported, denied, retryable failure, or terminal failure.
- Evidence and assumptions list.
- Usage and latency metadata.
- No hidden mutable cross-request state.

Specific contracts:

- **Intent contract:** candidate intent, concepts as unresolved references, filters/time interpretation, confidence, ambiguity questions.
- **Discovery contract:** candidate metadata/capabilities with provenance, freshness, and access status.
- **Planning contract:** source-neutral logical plan with references only to discovery results.
- **Generation contract:** parameterized query/operation artifact linked to a plan hash.
- **Validation contract:** independent pass/fail/obligations with machine-readable issue codes and checked references.
- **Analysis contract:** computed facts with input artifact references and limitations.
- **Visualization contract:** renderer-neutral spec and accessibility fallback.
- **Insight contract:** claims linked to evidence with uncertainty and causal status.
- **Composition contract:** user-facing response assembled only from approved artifacts, with provenance and caveats.

Agent registration is declarative. The orchestrator resolves required capabilities dynamically and handles unavailable/ambiguous implementations through fallback selection or a clear unsupported response.

---

## 16. MCP contracts

### Client-side contract

The client abstraction exposes server discovery, capability listing, resource reads, tool invocation, cancellation, health, and protocol/version negotiation. It normalizes transport errors while preserving safe diagnostic fields. It enforces endpoint allowlists, connection limits, timeouts, content-size limits, and correlation IDs.

### Server/connector contract

Each server declares:

- Server identity, version, owner, trust metadata, and protocol compatibility.
- Resources/tools and typed input/output schemas.
- Read/write and sensitivity classification.
- Authorization expectations and supported principal delegation.
- Pagination, rate, timeout, idempotency, and consistency behavior.
- Data lineage and metadata refresh behavior where possible.

A connector must not claim policy enforcement capabilities it does not provide. Platform-side controls compensate where possible; otherwise the capability is unavailable for that policy scope.

### Capability selection

The platform selects capabilities by declared contract compatibility, authorization, freshness, quality, and policy—not by application/server names. Multiple eligible capabilities can be ranked through configurable, explainable criteria; ambiguous choices can be surfaced to the user or administrator.

---

## 17. Testing and evaluation strategy

Testing is designed to detect both functional defects and architectural drift toward hard-coding. This section is a future plan; no implementation or tests are created by this document.

### Test layers

1. **Contract tests:** Validate agent, API, MCP, metadata, and artifact schemas across versions.
2. **Connector conformance tests:** Verify discovery, typed results, cancellation, scoping, errors, and declared security properties.
3. **Metadata-driven integration tests:** Run identical workflows against generated schemas with different object/field names and relationship layouts.
4. **Property-based tests:** Generate varied metadata and assert the planner only emits references present in authorized metadata.
5. **Security tests:** Attempt prompt injection in metadata/results, unauthorized field access, cross-tenant leakage, SQL injection, oversized results, policy bypass, and stale-schema execution.
6. **Query validation tests:** Exercise dialect parsing, parameter binding, plan equivalence, operation allowlists, cost/row/time limits, and alternative non-SQL capabilities.
7. **Agent evaluation:** Measure intent resolution, clarification quality, semantic-plan grounding, answer faithfulness, calibrated uncertainty, and unsupported-claim rate.
8. **Visualization evaluation:** Verify renderer compatibility, accessibility, appropriate alternatives, and behavior across arbitrary data shapes.
9. **Resilience tests:** Provider/server outage, retry exhaustion, cancellation, partial results, schema drift, stale catalog, and persistence failure.
10. **Performance tests:** Latency and resource budgets at workflow, agent, MCP, and query levels.
11. **Audit tests:** Verify complete provenance and ensure logs do not contain secrets or prohibited raw data.
12. **Onboarding test:** Demonstrate an unfamiliar application can be added using only registered metadata, policies, and a compatible connector/capability package, with no core-agent source edits.

### Architectural hard-coding gates

- Static scans and review rules for application/database/table/column names in core packages.
- Dependency rules preventing core imports of concrete provider, connector, or renderer packages.
- Tests that randomize names and vary schema topology.
- Fixtures with synthetic, unrelated domains and non-relational capabilities.
- Assertions that every generated reference resolves to current discovered metadata.
- Change review checklist requiring proof that new application support does not edit core agent logic.

Search-based checks are useful but insufficient on their own; semantic assumptions can be embedded in prompts, test fixtures, default config, or overly narrow contracts. Combine scans with randomized metadata and design review.

---

## 18. Development phases

### Phase 0 — Requirements and threat model
Confirm user journeys, deployment constraints, data classifications, identity model, threat actors, retention obligations, and research evaluation criteria. Record open questions and measurable success criteria.

### Phase 1 — Core contracts and boundaries
Define typed API, workflow, agent, metadata, semantic-plan, policy, MCP, and artifact contracts. Establish versioning and dependency rules before concrete integrations.

### Phase 2 — Control plane and capability registry
Implement configuration validation, provider/capability registration, identity context, secrets references, policy evaluation, audit foundation, and tenant isolation.

### Phase 3 — MCP discovery and metadata catalog
Implement MCP client abstraction, server trust/registration, dynamic capability and schema discovery, metadata provenance/freshness, and conformance requirements.

### Phase 4 — Semantic planning and secure execution
Build source-neutral logical planning, metadata-grounded query compilation, independent validation, authorization binding, execution broker, and budget enforcement. Support non-SQL capability paths where discovered.

### Phase 5 — Multi-agent orchestration
Add registry-driven agent invocation, workflow state machine, artifact handoffs, cancellation/retry/budget controls, and clarification paths. Verify new agents can be registered without fixed dependencies.

### Phase 6 — Conversational and voice experience
Build session/context controls, API streaming, STT/TTS adapters, consent and retention settings, and accessible web interaction.

### Phase 7 — Results, visualization, dashboards, insights
Add typed result analysis, renderer registry, dashboard specifications, lineage, uncertainty-aware root-cause exploration, and evidence-linked recommendations.

### Phase 8 — Evaluation and hard-coding audit
Run conformance, security, randomized-schema, resilience, accessibility, performance, and research evaluations. Perform explicit source/prompt/config scan for forbidden assumptions and remediate before release.

### Phase 9 — Operational readiness
Establish deployment templates, observability, incident response, provider/server lifecycle, schema drift handling, migrations, backup/restore, and governance operations.

Each phase has exit criteria. In particular, Phase 4 is not complete until execution is policy-bound and independently validated; Phase 8 is not complete until the platform passes the unfamiliar-application onboarding test without core-agent changes.

---

## 19. Hard-coding risk register and prevention mechanisms

| Risk location | How hard-coding can slip in | Prevention abstraction/control |
|---|---|---|
| Agent prompts | Named tables, fields, products, or app vocabulary in examples/instructions | Provider-neutral prompt templates; metadata passed as scoped structured context; prompt lint and randomized-schema evaluation |
| Intent taxonomy | Closed list of CRM/ERP-style entities or tasks | Extensible intent/capability taxonomy with unknown/clarification path |
| Context resolution | Fixed time fields, customer identifiers, or relationship assumptions | Typed context plus discovered semantic roles and explicit relationship evidence |
| Discovery | Server names or schema paths embedded in discovery code | Capability registry and MCP discovery contract |
| Semantic planner | Assumed join paths, measures, or business definitions | Logical plan grounded in approved semantic/structural metadata |
| SQL generation | Dataset-specific SQL snippets and dialect assumptions | Query compiler registry by declared language/capability; plan-to-query translation |
| SQL validation | Allow/deny lists of familiar table/column names | Metadata resolution, parser AST, plan equivalence, policy engine, and generic budgets |
| Execution | Direct database connection embedded in agents | Execution broker and MCP/database interface adapters |
| Authorization | Role-name or application-specific checks in agent code | Policy decision point with principal/resource/action attributes |
| Result analysis | Named KPI formulas or domain-specific causal rules | Registered semantic calculations and evidence-linked statistical methods |
| Visualization | Permanent mapping from table/entity to chart type | Renderer capability registry and data-shape/task-based selection |
| Dashboard | Fixed page composition or business-unit layout | Versioned dashboard specification and layout policy |
| Recommendations | Hard-coded actions or assumed operational authority | Evidence-backed recommendation contract, policy constraints, human approval |
| MCP integrations | Connector assumptions leaking into core | Adapter packages conforming to MCP and connector contracts |
| Provider usage | One model vendor, endpoint, or model identifier in code | Provider interface and externally validated provider configuration |
| Speech | Fixed transcription service or language | STT/TTS interfaces with locale/capability discovery and user preference |
| Persistence | One storage product or schema assumptions in agents | Persistence interface, migrations owned by adapter, artifact contracts |
| Configuration | Secrets, URLs, ports, tenant defaults, or model IDs in source | Typed external configuration, secret references, secure defaults, startup validation |
| Frontend | Hard-coded fields/charts/forms for one dataset | Schema-driven artifact renderer and plugin registry |
| Tests and demos | Real customer/app schema becomes the implicit specification | Synthetic randomized schemas, unrelated fixtures, connector conformance suites |
| Error handling | App-specific fallback silently invents meaning | Explicit unsupported/clarification/error outcomes |
| Metrics | Domain-specific event dimensions or sensitive labels | Generic telemetry contract with approved, privacy-reviewed attributes |
| Migrations | Core storage coupled to one application's schema | Platform-owned storage contracts separated from source-system metadata |
| Documentation | Examples mistaken for normative core behavior | Label examples as illustrative; include counterexamples and unknown-schema onboarding |
| Agent graph | Fixed agent-to-agent calls blocking extensions | Registry-driven capability selection and orchestrator-owned workflow |
| Caching | Cache keys omit tenant, policy, metadata version, or principal scope | Scoped cache abstraction with policy/version-aware keys and invalidation |
| Data export | Export path bypasses result policy | Export as an authorized artifact capability with re-authorization and audit |
| Root-cause analysis | Correlation presented as causal explanation | Causal status field, evidence requirements, uncertainty calibration, and validation step |

---

## 20. Design review checklist

Before accepting any future implementation change, reviewers should ask:

- Does core logic contain a literal application, database, schema, table, column, product, customer, or business-rule assumption?
- Can a new application be supported by registering capabilities and metadata without changing core agents?
- Are all query references grounded in current, authorized metadata?
- Are relationship paths discovered or explicitly governed rather than inferred from names?
- Can each provider and connector be replaced through its interface?
- Is every model output validated before it affects execution or user-visible claims?
- Does the workflow fail safely on missing metadata, stale schemas, unavailable policy, or unsupported operations?
- Are tenant/principal scope and data classification preserved across cache, persistence, agents, and providers?
- Are visualization and dashboard decisions derived from task, data shape, capability, and accessibility metadata?
- Can randomized schemas and unrelated domains pass the same conformance suite?
- Are provenance, uncertainty, and limitations visible to users at the correct permission level?

---

## 21. Key research and design decisions still to resolve

These are intentionally open and should be settled during Phase 0 rather than embedded as assumptions:

- Target deployment model and tenancy boundaries.
- Whether semantic mappings are administrator-curated, learned with review, or both.
- Supported SQL/query languages and policy enforcement guarantees of source connectors.
- Which voice providers and audio-retention model are acceptable.
- Definition and evaluation protocol for root-cause analysis and recommendations.
- Human-approval thresholds for actions beyond read-only analytics.
- Data residency, retention, and model-provider restrictions.
- Whether dashboard refreshes are scheduled, user-triggered, or event-driven.
- Research benchmarks, baselines, datasets, and privacy constraints.

No decision above permits schema- or application-specific logic in reusable core agents.
