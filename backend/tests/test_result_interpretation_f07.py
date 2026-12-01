from __future__ import annotations

from app.agents.result_interpretation import interpret_analysis_result
from app.contracts.agents import SemanticIntent
from app.contracts.query_result import QueryResult
from app.contracts.visualization import AnalyticsResult, VisualizationSpec


def _analysis(rows: list[dict], columns: list[dict], *, truncated: bool = False) -> AnalyticsResult:
    return AnalyticsResult(
        result=QueryResult(
            columns=columns,
            rows=rows,
            metadata={"row_count": len(rows), "truncated": truncated},
            execution_time_ms=1.0,
        ),
        visualization=VisualizationSpec(
            task="comparison",
            mark="bar",
            rationale="Test",
            accessibility_description="Test bar chart",
        ),
    )


def test_interpretation_empty_and_single_row() -> None:
    q = SemanticIntent(question="Revenue by region")
    empty = interpret_analysis_result(q, _analysis([], [{"id": "region"}, {"id": "rev"}]))
    assert "No rows" in empty.summary
    assert empty.anomalies == []
    assert empty.data_limitations

    single = interpret_analysis_result(q, _analysis([{"region": "north", "rev": 0}], [{"id": "region"}, {"id": "rev"}]))
    assert single.key_metrics[0]["value"] == 1
    assert any("Single-row" in lim for lim in single.data_limitations)


def test_interpretation_comparisons_zero_division_negatives_and_anomalies() -> None:
    q = SemanticIntent(question="Metric by group")
    rows = [
        {"grp": "a", "val": 0.0},
        {"grp": "b", "val": -10.0},
        {"grp": "c", "val": 10.0},
        {"grp": "d", "val": 12.0},
        {"grp": "e", "val": 11.0},
        {"grp": "f", "val": 100.0},
        {"grp": "g", "val": None},
    ]
    interp = interpret_analysis_result(q, _analysis(rows, [{"id": "grp"}, {"id": "val"}], truncated=True))
    assert interp.comparisons
    assert interp.trends
    assert interp.anomalies  # 100.0 is >= 2 SD from mean
    assert any("truncated" in lim.lower() for lim in interp.data_limitations)
    assert any("missing" in lim.lower() for lim in interp.data_limitations)
