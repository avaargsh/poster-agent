"""Balanced measurement schedule and paired latency summaries.

An observation is admitted only after the caller verifies its raw benchmark
records. This module does not itself establish a common host or provenance.
"""

import math

_COHORTS = ("regression", "challenge")


def schedule(rounds: int) -> list[tuple[str, str]]:
    """Use even round counts to balance the first and second positions."""
    if type(rounds) is not int or rounds not in (2, 4, 6):
        raise ValueError("rounds must be 2, 4 or 6")
    return [("reference", "candidate"), ("candidate", "reference")] * (rounds // 2)


def _quantile(values: list[float], q: float) -> float:
    return sorted(values)[math.ceil(len(values) * q) - 1]


def summarize(observations: list[dict], rounds: int) -> dict:
    """Pair each case within a round; never use ratios of unrelated quantiles."""
    expected = [(i, side) for i, order in enumerate(schedule(rounds)) for side in order]
    if len(observations) != len(expected):
        raise ValueError("incomplete balanced schedule")
    case_ids = {}
    try:
        for item, (i, side) in zip(observations, expected, strict=True):
            if (
                type(item["round"]) is not int
                or item["round"] != i
                or item["side"] != side
                or item["verified"] is not True
                or set(item["cohorts"]) != set(_COHORTS)
            ):
                raise ValueError("unverified or out-of-order observation")
            for name in _COHORTS:
                rows = item["cohorts"][name]
                if (
                    not isinstance(rows, dict)
                    or len(rows) != 60
                    or any(type(key) is not str or not key for key in rows)
                    or set(rows) != case_ids.setdefault(name, set(rows))
                ):
                    raise ValueError("case identity mismatch")
                if any(
                    type(v) not in (int, float) or not math.isfinite(v) or v <= 0
                    for v in rows.values()
                ):
                    raise ValueError("invalid latency observation")
    except (KeyError, TypeError, OverflowError) as exc:
        raise ValueError("invalid observation") from exc

    cohorts = {}
    for name in _COHORTS:
        ratios = []
        per_round = []
        for i, order in enumerate(schedule(rounds)):
            paired = {
                item["side"]: item["cohorts"][name]
                for item in observations[2 * i : 2 * i + 2]
            }
            ref, candidate = paired["reference"], paired["candidate"]
            current = [candidate[key] / ref[key] for key in sorted(case_ids[name])]
            if any(not math.isfinite(v) or v <= 0 for v in current):
                raise ValueError("invalid latency ratio")
            ratios.extend(current)
            per_round.append(
                {
                    "round": i,
                    "order": list(order),
                    "ratio_p50": _quantile(current, 0.5),
                    "ratio_p95": _quantile(current, 0.95),
                }
            )
        cohorts[name] = {
            "paired_count": len(ratios),
            "ratio_p50": _quantile(ratios, 0.5),
            "ratio_p95": _quantile(ratios, 0.95),
            "rounds": per_round,
        }
    return {
        "scope": "paired_latency_statistics_only",
        "timing_is_release_gate": False,
        "common_host_verified": False,
        "rounds": rounds,
        "observations": observations,
        "cohorts": cohorts,
    }
