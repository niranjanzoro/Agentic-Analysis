# Phase 9: Multi-turn conversational analytics

`ConversationalAnalyticsEngine` combines the persisted `ConversationQueryState`, the current
message, and freshly discovered `GenericSchemaContext`. `IntentAgent.interpret_update` asks the
configured language-model provider for a typed semantic patch. A new request replaces active query
slots; a refinement merges only slots present in that patch. Time-only refinements therefore keep
the active measure and grouping, while dimension and filter refinements add runtime-discovered
semantic values. The merged `SemanticIntent` is executed through `AnalyticsQueryPipeline`.

Conversation state contains only generic slots: application, data source, metrics, dimensions,
filters, time range, sort, limit, previous query, previous result, and dashboard state. It retains
no application-specific query fields. Clarification turns are persisted without running a query.
Successful turns persist the merged query and its `AnalyticsResult`; query planning and validation
remain responsible for resolving semantic values against current source metadata.

The engine is dependency-injected with persistence, intent interpretation, and the analytics
pipeline. This keeps provider configuration and source discovery at the application boundary. The
frontend can consume the response state and trusted analytics artifact without receiving generated
frontend code. `shared/contracts/agent-state.schema.json` publishes the state structure.

Tests exercise the same engine against observatory, volcanology, linguistics, and botany schemas,
including a new query, time refinement, breakdown, and filter refinement.
