"""Summarizes recorded desktop timings.

python scripts/measure_desktop.py --results metrics.json

metrics.json: [{"scenario": str, "engine": str, "valuesMs": [float]}]. Runs with the same
scenario and engine merge.
Exit code 1 when a scenario misses its fixed target.
"""

import argparse
import json
import math
import statistics
import sys

# Proposed limits. Frame-time regression needs a browser baseline, so it is reported, not judged.
TARGETS = {"warm-switch": ("p95 <= 100 ms", lambda row: row["p95"] <= 100)}


def percentile95(values):
    if not values:
        raise ValueError("At least one measurement is required")
    ordered = sorted(values)
    return ordered[math.ceil(len(ordered) * 0.95) - 1]


def summarize(records):
    merged = {}
    for record in records:
        key = (record["scenario"], record["engine"])
        merged.setdefault(key, []).extend(float(v) for v in record["valuesMs"])
    rows = {}
    for key, values in merged.items():
        row = {
            "count": len(values),
            "median": statistics.median(values),
            "p95": percentile95(values),
            "max": max(values),
        }
        target = TARGETS.get(key[0])
        row["target"] = target[0] if target else None
        row["pass"] = target[1](row) if target else None
        rows[key] = row
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description="Summarize desktop timings.")
    parser.add_argument("--results", required=True)
    args = parser.parse_args(argv)
    with open(args.results, encoding="utf-8") as f:
        rows = summarize(json.load(f))
    failed = False
    for (scenario, engine), row in sorted(rows.items()):
        verdict = {True: "pass", False: "FAIL", None: "-"}[row["pass"]]
        print(
            f"{scenario:<18} {engine:<12} n={row['count']:<5} "
            f"median={row['median']:.1f} p95={row['p95']:.1f} max={row['max']:.1f} "
            f"{row['target'] or ''} {verdict}"
        )
        if row["count"] < 100 and scenario == "warm-switch":
            print("  note: at least 100 warm-switch observations are required")
        failed |= row["pass"] is False
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
