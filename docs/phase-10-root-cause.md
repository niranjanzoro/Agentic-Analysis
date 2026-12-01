# Phase 10: Evidence-based root-cause analysis

`RootCauseAnalysisEngine` compares a user-selected semantic metric across two explicitly defined
cohorts. It creates aggregate evidence queries, discovers candidate dimensions from runtime field
types and semantic metadata, follows discovered entity relationships when the metric maps to an
entity, then queries each candidate dimension in both cohorts through the validated analytics
pipeline. Unresolvable or unusable candidates are excluded from factor ranking.

The result separates `observed_data` (cohort values and metric change), `derived_analysis`
(method, queries, ranked factors, category-level evidence, and limitations), `interpretation`, and
`recommendation`. Factor evidence lists the exact category values and counts in each cohort,
cohort shares, and a symmetric decomposition of the metric change into composition and
within-category contributions. The ranking sums absolute category contributions; it is an
association score, not a causal estimate. The response explicitly records
`causation_established: false`. No uncertainty or statistical significance test is performed.

`RootCauseExplainer` receives only the measured result and ranked analysis and returns a constrained
factor rank and investigation step, rather than free-form claims. The engine renders interpretation
from measured evidence and the selected rank, so the model cannot invent a contributing factor or
state a causal conclusion. Recommendations use validated generic investigation actions. The engine
accepts the existing query pipeline and provider interfaces through dependency injection;
candidate-specific query failures are retained as unusable candidates rather than promoted to
findings.

Tests exercise unrelated commerce, workforce, materials, and particle-observation schemas, as well
as relationship traversal and exclusion of cohort and metric fields.
