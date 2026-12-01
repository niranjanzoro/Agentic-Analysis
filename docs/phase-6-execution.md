# Phase 6: Generic validated-query execution

Phase 6 connects the Phase 5 validated-query boundary to MCP through `QueryExecutionService`.

- Only a `ValidatedQuery` can enter this service. It applies a configured timeout and caps the source request to the configured maximum row count.
- MCP server selection is resolved from `ValidatedQuery.server_id` through the injected catalog factory; application identifiers and query details pass through as opaque runtime values.
- The result normalizer accepts generic column descriptors or names and mapping- or array-shaped rows. It preserves source metadata and opaque pagination cursors without interpreting domain identifiers, returns empty results consistently, and reports `columns`, `rows`, `metadata`, and `execution_time_ms`.
- Failures from MCP, the database, timeout, or malformed responses surface as `QueryExecutionError` with a structured code and safe message. The MCP connector continues to perform its own read-only SQL validation and row limit at the execution boundary.
- Every execution outcome is audited with source identifiers, validation ID, outcome, limit, duration, and error code. SQL text, bound values, and principal data are deliberately excluded. An audit logger can be injected; the default uses the application logger.
- If an MCP source provides `next_cursor`, it is kept opaque in result metadata. The core does not invent a cursor protocol; continued-page arguments remain a source capability/API-contract concern, while the validated SQL row limit bounds every execution.

Different field identifiers, row shapes, empty responses, source errors, and timeout behavior are covered by `backend/tests/test_query_execution.py`. The normalized cross-language contract is `shared/contracts/query-result.schema.json`.
