"""Paired engineering-contract analysis; unknown checks are never passes."""

from collections import Counter, defaultdict

_METRICS = (
    ("slot_validity", "slot_valid"),
    ("brand_compliance", "brand_compliance"),
    ("protected_invariants", "protected_invariants"),
    ("no_text_overflow", "text_overflow"),
    ("render_success", "render_ok"),
)


def _passed(row, prefix, field):
    value = row.get(f"{prefix}_{field}")
    if type(value) is not bool:
        return None
    return not value if field == "text_overflow" else value


def case_findings(row: dict) -> dict:
    """Label non-passing and unknown checks, not inferred root causes."""
    findings = {}
    for prefix in ("baseline", "candidate"):
        failed, unknown = [], []
        for name, field in _METRICS:
            value = _passed(row, prefix, field)
            if value is False:
                failed.append(name)
            elif value is None:
                unknown.append(name)
        findings[f"{prefix}_failed_checks"] = ";".join(failed)
        findings[f"{prefix}_unverified_checks"] = ";".join(unknown)
    return findings


def _summarize(rows, comparable_render):
    summary = {}
    for name, field in _METRICS:
        if field == "render_ok" and not comparable_render:
            continue
        counts = Counter()
        for row in rows:
            before = _passed(row, "baseline", field)
            after = _passed(row, "candidate", field)
            if before is None or after is None:
                counts["unknown"] += 1
            elif before == after:
                counts["both_pass" if before else "both_fail"] += 1
            else:
                counts["improved" if after else "regressed"] += 1
        comparable = len(rows) - counts["unknown"]
        summary[name] = {
            "total": len(rows),
            "comparable": comparable,
            "unknown": counts["unknown"],
            "both_pass": counts["both_pass"],
            "both_fail": counts["both_fail"],
            "improved": counts["improved"],
            "regressed": counts["regressed"],
            "delta_pp": (
                round(100 * (counts["improved"] - counts["regressed"]) / comparable, 4)
                if comparable
                else None
            ),
        }
    return summary


def paired_analysis(rows: list[dict], *, comparable_render: bool) -> dict:
    """Report matched transitions overall and by candidate template cohort."""
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["candidate_template_id"]].append(row)
    return {
        "render_comparable": comparable_render,
        "overall": _summarize(rows, comparable_render),
        "by_candidate_template": {
            key: _summarize(grouped[key], comparable_render) for key in sorted(grouped)
        },
    }
