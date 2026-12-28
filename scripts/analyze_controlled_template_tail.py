"""Describe per-round Challenge latency ratios; fixed SVG lane is context, not correction."""

import math

_GROUPS = ("challenge_cohort", "candidate_template_id", "variant")
_LANES = ("baseline", "candidate")


def _summary(values):
    ordered = sorted(values)
    return {
        "paired_count": len(ordered),
        "ratio_p50": ordered[math.ceil(len(ordered) * 0.50) - 1],
        "ratio_p95": ordered[math.ceil(len(ordered) * 0.95) - 1],
        "slower_pairs": sum(value > 1.0 for value in ordered),
    }


def _metrics(pairs):
    return {lane: _summary([pair[f"{lane}_ratio"] for pair in pairs]) for lane in _LANES}


def analyze_round(reference_rows, candidate_rows):
    """Pair by case ID, preserving cohort/template/variant and both measured lanes."""
    try:
        by_side = []
        for rows in (reference_rows, candidate_rows):
            indexed = {}
            for row in rows:
                case = row["case_id"]
                if not case or case in indexed or any(not row[key] for key in _GROUPS):
                    raise ValueError("invalid Challenge case identity or group")
                indexed[case] = row
            if len(indexed) != 60:
                raise ValueError("expected 60 Challenge cases")
            by_side.append(indexed)
        reference, candidate = by_side
        if reference.keys() != candidate.keys():
            raise ValueError("Challenge case IDs differ")

        pairs = []
        for case in sorted(reference):
            ref, current = reference[case], candidate[case]
            if any(ref[key] != current[key] for key in _GROUPS):
                raise ValueError("Challenge grouping differs")
            pair = {"case_id": case, **{key: ref[key] for key in _GROUPS}}
            for lane in _LANES:
                r, c = (float(row[f"{lane}_latency_ms"]) for row in (ref, current))
                if not all(math.isfinite(value) and value > 0 for value in (r, c)):
                    raise ValueError("invalid Challenge latency")
                ratio = c / r
                if not math.isfinite(ratio) or ratio <= 0:
                    raise ValueError("invalid Challenge latency ratio")
                pair[f"{lane}_ratio"] = ratio
                pair[f"{lane}_reference_ms"] = r
                pair[f"{lane}_candidate_ms"] = c
            pairs.append(pair)

        groups = {}
        for field in _GROUPS:
            grouped = {}
            for pair in pairs:
                grouped.setdefault(pair[field], []).append(pair)
            groups[field] = {key: _metrics(items) for key, items in sorted(grouped.items())}
        return {
            "all_pairs": _metrics(pairs),
            "groups": groups,
            "worst_candidate_pairs": sorted(
                pairs, key=lambda pair: (-pair["candidate_ratio"], pair["case_id"])
            )[:5],
        }
    except (KeyError, TypeError, OverflowError) as exc:
        raise ValueError("invalid Challenge rows") from exc
