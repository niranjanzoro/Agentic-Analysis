from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from app.evaluation.framework import (
    METRIC_NAMES,
    EvaluationRunner,
    TargetFactory,
    load_fixture,
    write_report,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run generic analytics benchmark fixtures.")
    parser.add_argument("--fixtures", default="evaluation/fixtures/core.json")
    parser.add_argument("--output", default="evaluation/results/latest.json")
    parser.add_argument("--target", default=os.getenv("ANALYTICS_EVALUATION_TARGET"))
    parser.add_argument("--timeout-seconds", type=float, default=120.0)
    args = parser.parse_args()
    try:
        fixture = load_fixture(args.fixtures)
        if args.target:
            target = TargetFactory(args.target).create()
            report = asyncio.run(
                EvaluationRunner(target, timeout_seconds=args.timeout_seconds).run(fixture)
            )
        else:
            report = {
                "report_version": "1.0",
                "case_count": len(fixture.cases),
                "domains": sorted({case.domain for case in fixture.cases}),
                "categories": sorted({case.category for case in fixture.cases}),
                "metrics": {
                    name: {
                        "value": None,
                        "sample_count": 0,
                        "status": "unavailable",
                        "unit": "milliseconds" if name == "latency" else "ratio",
                        "reason": "No actual analytics evaluation target was configured.",
                    }
                    for name in METRIC_NAMES
                },
                "cases": [],
            }
        write_report(report, args.output)
        summary = {"output": str(Path(args.output).resolve()), "metrics": report["metrics"]}
        print(json.dumps(summary, indent=2))
        return 0
    except (OSError, ValueError, TypeError, ImportError, AttributeError) as error:
        print(f"Evaluation failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
