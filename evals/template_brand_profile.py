"""Separate instrumented repeat of the synthetic CPU benchmark."""

import cProfile
import pstats
from pathlib import Path


def profile_call(work):
    """Return the workload result and bounded, non-additive function timings."""
    profiler = cProfile.Profile()
    result = profiler.runcall(work)
    stats = pstats.Stats(profiler)
    rows = []
    for (filename, line, function), (primitive, calls, own, cumulative, _) in stats.stats.items():
        rows.append(
            {
                "file": Path(filename).name,
                "line": line,
                "function": function,
                "calls": calls,
                "primitive_calls": primitive,
                "self_ms": round(own * 1000, 3),
                "cumulative_ms": round(cumulative * 1000, 3),
            }
        )
    return result, {
        "scope": "separate_instrumented_repeat",
        "total_calls": stats.total_calls,
        "total_profiled_ms": round(stats.total_tt * 1000, 3),
        "top_self": sorted(rows, key=lambda row: row["self_ms"], reverse=True)[:30],
        "top_cumulative": sorted(rows, key=lambda row: row["cumulative_ms"], reverse=True)[:30],
        "note": "Instrumentation overhead applies; nested cumulative times are not additive.",
    }


def deterministic_rows(report):
    """Exclude wall-clock measurements from the repeatability comparison."""
    return [
        {key: value for key, value in row.items() if not key.endswith("_latency_ms")}
        for row in report["rows"]
    ]
