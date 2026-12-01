# Phase 13: Evaluation framework

The backend evaluation package loads generic, versioned JSON fixtures from
`backend/evaluation/fixtures/` and runs each case against an injected evaluation target.
The fixture suite covers aggregation, filtering, grouping, ranking, temporal analysis,
multi-table reasoning, conversation, visualization, and root cause analysis across several
unrelated synthetic domains. Expected values live only in those fixtures.

## Connecting a real runtime

Set `ANALYTICS_EVALUATION_TARGET` to a trusted Python factory path in `module:callable` form.
The factory returns an object with `async evaluate_case(case)`; it must call the actual
configured analytics components and return observed outputs. A returned mapping can include:

- `intent`, `schema_retrieval`, and `sql` for fixture comparisons
- `execution_success` for observed query execution status
- `visualization` for task and mark comparison
- `dashboard` for validation against the declarative dashboard contract and result fields
- `conversation` for structured follow-up state comparison
- `root_cause_evidence`: factor/evidence records; evidence-free factors do not count
- `authorization_denied` and `execution_invoked` for correct rejection measurement

Omit outputs for stages the target did not execute. Exceptions and timeouts are recorded as
failed cases, and missing observations remain unavailable. Per-case latency is measured around
the actual target invocation. `security_rejection_rate` is measured over fixture cases expected
to be denied and counts a rejection only when execution was not invoked.

Run from `backend/`:

```powershell
$env:ANALYTICS_EVALUATION_TARGET = "deployment.evaluation:build_target"
python -m app.evaluation.cli --fixtures evaluation/fixtures/core.json --output evaluation/results/latest.json
```

Without a configured target, the CLI still validates the fixtures and writes a report whose
metrics are explicitly marked unavailable. It does not use mock outputs or claim accuracy.

The runner does not branch on domain, application, entity, or field names. Scoring logic is
generic and compares runtime observations with fixture expectations.
