# Phase 8: Dynamic dashboard generation

`DashboardComposer` builds a dashboard from semantic user intent and a sequence of analytics artifacts. Every widget points to a runtime artifact ID, contains the result's validated `VisualizationSpec`, and lists only fields present in that result. Optional semantic display metadata can add a title, description, and units keyed by those returned fields.

The composer derives dashboard and widget titles from intent and semantic metadata. It packs widgets into a generic configurable grid based on renderer mark, not source application or schema. `DashboardSpec` validates unique widget IDs, grid bounds, and non-overlapping positions. The contract forbids undeclared properties, including executable frontend code.

The frontend's `DashboardView` resolves artifact references and renders the trusted generic `VisualizationView` component. It does not generate or evaluate code, and it does not inspect database schemas.

Backend tests compose one dashboard from four unrelated synthetic results with distinct shapes and metadata, and check unknown field references, layout collisions, and arbitrary frontend-code rejection. The shared dashboard and dashboard-result contracts describe the serialized shape.
