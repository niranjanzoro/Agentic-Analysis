# Phase 5: Semantic planning and validated SQL

Phase 5 adds `SQLGenerationAgent`, `SQLValidationAgent`, and `AnalyticsQueryPipeline`.

1. The generation agent asks the injected language-model provider for a semantic query plan. Its prompt includes the current intent and discovered metadata. The provider returns discovered entity/field references and exact discovered relationship objects; it does not author SQL.
2. The plan is checked against the runtime schema. Unknown identifiers, unsupported types, unconnected joins, and invalid operations fail closed.
3. A deterministic compiler creates a parameterized read query using identifiers quoted for the dialect advertised by the selected MCP application. Values remain separate bound parameters.
4. The validation agent checks the plan and field types again, regenerates and compares the canonical SQL, parses it using the discovered dialect, verifies entity/field references and limit, then asks the injected authorization provider to authorize the exact source/entities/fields/relationships.
5. The pipeline passes only a `ValidatedQuery` to the MCP catalog, after validation and authorization succeed.

The dialect is optional runtime MCP metadata (`query_dialect` on an application descriptor), not a core default. Schema discovery remains usable for non-SQL MCP sources; SQL generation fails closed when the selected source has not advertised a supported SQL dialect. The generic MySQL demonstration connector advertises the dialect it serves. Other MCP servers advertise their query dialect and must honor the shared named-bind query contract or adapt it at their own boundary.

Filter and aggregation checks use discovered field `type` values and, where a source type is not classifiable, optional `semantic_type` metadata. Unknown field types cannot be used in value filters or numeric aggregation until the MCP server describes their generic semantic type. Join keys must exist on both discovered entities and have compatible discovered types.

Contracts are in `backend/app/contracts/query_plan.py` and `shared/contracts/query-plan.schema.json`. The four pipeline fixtures cover CRM-like, ERP-like, HRMS-like, and unrelated synthetic schemas. Their identifiers exist only in tests; reusable agents contain no source schemas or business mappings.

Authorization and language-model implementations remain injected abstractions. Callers must provide a policy implementation and principal when composing the pipeline. MCP retains its independent read-only SQL validation as a final execution-boundary defense.
