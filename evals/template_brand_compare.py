"""Check output equivalence across synthetic benchmark runs, not timing fairness."""

import argparse
import csv
import json
from pathlib import Path

_IDENTITY_FIELDS = ("dataset_id", "dataset_sha256", "brand_binding", "font_profile")
_LANES = ("fixed_template_baseline", "template_brand_candidate")
_LATENCY_FIELDS = {"baseline_latency_ms", "candidate_latency_ms"}


def _scopes(report):
    try:
        scopes = tuple(report["pipelines"][lane]["render"]["timing_scope"] for lane in _LANES)
    except (KeyError, TypeError):
        return None
    return scopes if all(isinstance(scope, str) and scope for scope in scopes) else None


def _case_index(report):
    rows = report.get("rows")
    count = report.get("case_count")
    if type(count) is not int or count < 1 or not isinstance(rows, list) or len(rows) != count:
        return None
    indexed = {}
    for row in rows:
        if not isinstance(row, dict):
            return None
        key = row.get("case_id")
        if not isinstance(key, str) or not key or key in indexed:
            return None
        indexed[key] = {name: value for name, value in row.items() if name not in _LATENCY_FIELDS}
    return indexed


def compare_reports(before: dict, after: dict) -> dict:
    """Reject identity, coverage, schema or non-latency output drift."""
    differences = []
    for field in _IDENTITY_FIELDS:
        if not before.get(field) or before.get(field) != after.get(field):
            differences.append(f"identity:{field}")
    if _scopes(before) is None or _scopes(before) != _scopes(after):
        differences.append("identity:timing_scope")
    left, right = _case_index(before), _case_index(after)
    if left is None or right is None:
        differences.append("coverage:invalid_or_duplicate_cases")
    elif left.keys() != right.keys():
        differences.append("coverage:case_ids")
    else:
        for key in sorted(left):
            for field in sorted(left[key].keys() | right[key].keys()):
                if (
                    field not in left[key]
                    or field not in right[key]
                    or left[key][field] != right[key][field]
                ):
                    differences.append(f"case:{key}:{field}")
    return {
        "comparable": not differences,
        "case_count": len(left) if left is not None else 0,
        "differences": differences,
    }


def load_report(directory: Path) -> dict:
    """Read the saved JSON summary and CSV from one benchmark output directory."""
    summary_path = directory / "template_brand_benchmark_summary.json"
    cases_path = directory / "template_brand_benchmark_cases.csv"
    report = json.loads(summary_path.read_text(encoding="utf-8"))
    with cases_path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames or []
        if not fields or len(set(fields)) != len(fields) or "case_id" not in fields:
            raise ValueError("invalid case CSV header")
        rows = list(reader)
        if any(None in row or None in row.values() for row in rows):
            raise ValueError("invalid case CSV row width")
    return report | {"rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    result = compare_reports(load_report(args.before), load_report(args.after))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result["comparable"]:
        parser.exit(1, "benchmark outputs differ; no output-equivalent speedup claim\n")


if __name__ == "__main__":
    main()
