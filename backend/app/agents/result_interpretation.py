from __future__ import annotations

import math
import statistics
from collections.abc import Mapping
from typing import Any

from app.contracts.agents import SemanticIntent
from app.contracts.analytics_response import StructuredInterpretation
from app.contracts.dashboard import DashboardSpec
from app.contracts.visualization import AnalyticsResult


def interpret_analysis_result(
    query: SemanticIntent,
    analysis: AnalyticsResult,
    *,
    dashboard: DashboardSpec | None = None,
    evidence_fields: list[str] | None = None,
) -> StructuredInterpretation:
    """Deterministically compute grounded analytical metrics, comparisons, trends, and limitations."""
    result = analysis.result
    rows = result.rows
    fields = list(evidence_fields or _column_ids(result.columns))
    row_count = len(rows)
    charts = [
        {
            "mark": analysis.visualization.mark,
            "task": analysis.visualization.task,
            "rationale": analysis.visualization.rationale,
        }
    ]
    if dashboard is not None:
        charts = [
            {
                "widget_id": w.widget_id,
                "mark": w.visualization.mark,
                "task": w.visualization.task,
                "title": w.title,
            }
            for w in dashboard.widgets
        ] or charts
    tables = [
        {
            "columns": fields,
            "row_count": row_count,
            "truncated": bool(result.metadata.get("truncated", False)),
        }
    ]
    limitations: list[str] = []
    if result.metadata.get("truncated"):
        limitations.append("Results were truncated at the configured row limit.")

    if row_count == 0:
        limitations.append("No rows matched the validated query.")
        return StructuredInterpretation(
            question=query.question,
            summary="No rows matched the validated query.",
            key_metrics=[],
            observations=["The query returned zero rows."],
            comparisons=[],
            trends=[],
            anomalies=[],
            charts=charts,
            tables=tables,
            data_limitations=limitations,
            evidence_references=fields,
        )

    numeric_cols, category_cols, missing_counts = _classify_columns(rows, fields)
    for col, missing in missing_counts.items():
        if missing > 0:
            limitations.append(f"Field '{col}' has {missing} missing/null value(s).")

    key_metrics: list[dict[str, Any]] = [{"name": "row_count", "value": row_count}]
    observations: list[str] = [f"Returned {row_count} row(s) across {len(fields)} field(s)."]
    comparisons: list[str] = []
    trends: list[str] = []
    anomalies: list[str] = []

    for col in numeric_cols:
        values = [float(r[col]) for r in rows if _is_finite_number(r.get(col))]
        if not values:
            continue
        col_sum = round(sum(values), 4)
        col_min = round(min(values), 4)
        col_max = round(max(values), 4)
        col_mean = round(statistics.fmean(values), 4)
        key_metrics.append(
            {
                "field": col,
                "count": len(values),
                "sum": col_sum,
                "mean": col_mean,
                "min": col_min,
                "max": col_max,
            }
        )
        observations.append(
            f"{col}: mean={col_mean}, min={col_min}, max={col_max}, sum={col_sum}."
        )

        # Group comparison if a categorical column exists and >= 2 rows
        if category_cols and len(values) >= 2:
            cat_col = category_cols[0]
            pairs = [
                (str(r.get(cat_col)), float(r[col]))
                for r in rows
                if _is_finite_number(r.get(col)) and r.get(cat_col) is not None
            ]
            if len(pairs) >= 2:
                top_cat, top_val = max(pairs, key=lambda item: item[1])
                low_cat, low_val = min(pairs, key=lambda item: item[1])
                diff = round(top_val - low_val, 4)
                if low_val != 0:
                    pct = round((diff / abs(low_val)) * 100, 2)
                    comparisons.append(
                        f"Highest {col} is '{top_cat}' ({round(top_val, 4)}) vs lowest '{low_cat}' ({round(low_val, 4)}), difference {diff} ({pct}%)."
                    )
                else:
                    comparisons.append(
                        f"Highest {col} is '{top_cat}' ({round(top_val, 4)}) vs lowest '{low_cat}' ({round(low_val, 4)}), difference {diff}."
                    )

        # Trend if >= 2 rows
        if len(values) >= 2:
            first_v, last_v = values[0], values[-1]
            delta = round(last_v - first_v, 4)
            direction = "increased" if delta > 0 else ("decreased" if delta < 0 else "remained unchanged")
            trends.append(
                f"Across ordered rows, {col} {direction} from {round(first_v, 4)} to {round(last_v, 4)} (delta {delta})."
            )

        # Anomaly detection only with sufficient observations (>= 4) and non-zero spread
        if len(values) >= 4:
            stdev = statistics.pstdev(values)
            if stdev > 0:
                mean = statistics.fmean(values)
                for idx, val in enumerate(values):
                    z = abs(val - mean) / stdev
                    if z >= 2.0:
                        anomalies.append(
                            f"Row {idx} {col}={round(val, 4)} deviates by {round(z, 2)} SD from mean {round(mean, 4)}."
                        )
        else:
            limitations.append(
                f"Insufficient observations ({len(values)}) for statistical anomaly detection on '{col}'."
            )

    if row_count == 1:
        limitations.append("Single-row result cannot establish trends or comparisons.")
    limitations.append("Observations are descriptive only and do not establish causation.")

    summary_parts = [f"Analyzed {row_count} row(s) for '{query.question}'."]
    if comparisons:
        summary_parts.append(comparisons[0])
    elif observations:
        summary_parts.append(observations[-1])

    return StructuredInterpretation(
        question=query.question,
        summary=" ".join(summary_parts),
        key_metrics=key_metrics,
        observations=observations,
        comparisons=comparisons,
        trends=trends,
        anomalies=anomalies,
        charts=charts,
        tables=tables,
        data_limitations=list(dict.fromkeys(limitations)),
        evidence_references=fields,
    )


def _column_ids(columns: list[Any]) -> list[str]:
    ids: list[str] = []
    for col in columns:
        if isinstance(col, str):
            ids.append(col)
        elif isinstance(col, Mapping):
            val = col.get("id") or col.get("name")
            if isinstance(val, str):
                ids.append(val)
    return ids


def _is_finite_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _classify_columns(
    rows: list[dict[str, Any]], fields: list[str]
) -> tuple[list[str], list[str], dict[str, int]]:
    numeric: list[str] = []
    categorical: list[str] = []
    missing_counts: dict[str, int] = {}
    for col in fields:
        vals = [r.get(col) for r in rows]
        missing_counts[col] = sum(1 for v in vals if v is None)
        non_null = [v for v in vals if v is not None]
        if non_null and all(_is_finite_number(v) for v in non_null):
            numeric.append(col)
        elif non_null:
            categorical.append(col)
    return numeric, categorical, missing_counts
