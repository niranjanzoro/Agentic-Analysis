# Phase 4: Source-neutral agents

Phase 4 adds three composable agents under `backend/app/agents`:

- `IntentAgent` asks an injected language-model provider for a validated semantic intent. It does not emit SQL or physical object mappings.
- `ConversationContextAgent` loads and stores typed, bounded turn history through the persistence provider interface. Conversation state records opaque server/source IDs, semantic intent, discovered context, and pending clarification.
- `SchemaDiscoveryAgent` checks advertised metadata capabilities, retrieves schema/entity/field/relationship metadata through the MCP catalog contract, then asks an injected language-model provider to select relevant discovered identifiers for an intent. The selection is intersected with the actual discovered entity and field IDs before it is returned.

The contracts are defined in Python at `backend/app/contracts/agents.py` and the language-neutral conversation state contract is `shared/contracts/agent-state.schema.json`.

No provider implementation, orchestration loop, SQL generation, or application API wiring is added in this phase. These agents receive providers via constructor injection so provider and orchestration choices remain outside their logic. `max_turns` and model options are supplied at composition time. A newly connected source needs only to implement the existing MCP metadata contract; the agent source code does not change.

Tests use two independently shaped synthetic metadata sources (`aquifer_samples` and `storm_tracks`) that are unrelated to the demonstration enterprise schemas. Tests also verify semantic intent validation, persisted state bounds, capability checks, and rejection of model-invented entity/field IDs.
