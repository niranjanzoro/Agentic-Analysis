# Phase 7: Automatic visualization selection

Phase 7 adds a deterministic visualization selector after validated MCP query execution. `AnalyticsQueryPipeline` returns an `AnalyticsResult` containing the normalized data and a renderer-neutral `VisualizationSpec`.

The selector reads result columns, per-column metadata, observed values and cardinality. For generated queries it also joins output positions to the validated semantic plan and discovered field metadata, so source types and time roles remain available even when the connector returns generic aliases. Semantic intent and the applied aggregation are carried into task, accessibility, and rationale fields.

Selection uses data shape: a temporal dimension with a numeric measure suggests a line view; a categorical dimension with a numeric measure suggests a bar view when cardinality is manageable; a single numeric aggregate suggests a KPI; two numeric fields suggest a scatter view. Empty, unknown, unsupported, or overly dense results fall back to a generic table. The category threshold is configurable on `VisualizationSelector`.

The frontend consumes only `AnalyticsResult`, output field references, encodings, and accessibility text. `VisualizationView` renders those marks generically and uses a table fallback for unsupported or malformed encodings. It contains no source schema or entity-to-chart mapping.

Tests use synthetic time, material, sensor, and opaque result shapes and verify selection does not depend on their identifiers.
