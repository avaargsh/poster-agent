"""Prepare and summarize private, pack-bound, observed editing-task records."""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import fmean

from scripts.summarize_template_blind_review import (
    MAX_BALLOTS,
    METHODS,
    SIDES,
    InvalidReview,
    _identifier,
    _read,
    read_key,
)
from scripts.template_edit_receipts import verify_task_receipts

FIELDS = [
    "pack_id",
    "operator_id",
    "case_id",
    "side",
    "attempt_order",
    "outcome",
    "elapsed_ms",
    "edit_actions",
    "start_snapshot_sha256",
    "final_png_sha256",
    "task_trace_sha256",
]
OUTCOMES = ("COMPLETED", "FAILED", "SKIP")
EFFORT = ("elapsed_ms", "edit_actions")
DIGESTS = ("start_snapshot_sha256", "final_png_sha256", "task_trace_sha256")


def _bound_key(path: Path):
    cases, key_digest, pack_id = read_key(path)
    if pack_id is None:
        raise InvalidReview("editing study requires a committed review pack")
    return cases, key_digest, pack_id


def prepare(key: Path, operator_id: str, output: Path) -> None:
    """Write an empty sheet; never export the hidden A/B mapping."""
    cases, _, pack_id = _bound_key(key)
    if not _identifier(operator_id):
        raise InvalidReview("invalid pseudonymous operator ID")
    with output.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, FIELDS)
        writer.writeheader()
        for case_id in sorted(cases):
            for side in SIDES:
                writer.writerow(
                    {
                        "pack_id": pack_id,
                        "operator_id": operator_id,
                        "case_id": case_id,
                        "side": side,
                    }
                )


def _number(value: str, *, zero_allowed: bool, field: str) -> int:
    if not re.fullmatch(r"0|[1-9][0-9]{0,8}", value) or (not zero_allowed and value == "0"):
        raise InvalidReview(f"invalid {field}")
    return int(value)


def _parse_sheet(
    path: Path,
    cases: dict,
    pack_id: str,
    evidence_dir: Path | None = None,
    *,
    require_render_receipts: bool = False,
):
    reader = csv.DictReader(io.StringIO(_read(path), newline=""), strict=True)
    if reader.fieldnames != FIELDS:
        raise InvalidReview("CSV columns do not match the observed-task sheet")
    expected = {(case_id, side) for case_id in cases for side in SIDES}
    operator = None
    tasks = {}
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise InvalidReview("wrong number of CSV columns")
        row = {field: value.strip() for field, value in row.items()}
        if row["pack_id"] != pack_id:
            raise InvalidReview("wrong review pack")
        if not _identifier(row["operator_id"]):
            raise InvalidReview("invalid pseudonymous operator ID")
        if operator is None:
            operator = row["operator_id"]
        elif operator != row["operator_id"]:
            raise InvalidReview("one operator per sheet")
        identity = row["case_id"], row["side"]
        if identity not in expected or identity in tasks:
            raise InvalidReview("unknown or duplicate task")
        outcome = row["outcome"]
        if outcome not in OUTCOMES:
            raise InvalidReview("outcome must be COMPLETED, FAILED or SKIP")
        if outcome == "SKIP":
            if any(row[f] for f in ("attempt_order", *EFFORT, *DIGESTS)):
                raise InvalidReview("skipped tasks must have blank measurements and receipts")
            tasks[identity] = {"outcome": outcome}
            continue
        if row["attempt_order"] not in {"1", "2"}:
            raise InvalidReview("invalid attempt order")
        for field in DIGESTS:
            if field == "final_png_sha256" and outcome == "FAILED" and not row[field]:
                continue
            if not re.fullmatch(r"[0-9a-f]{64}", row[field]):
                raise InvalidReview(f"invalid {field}")
        tasks[identity] = {
            "outcome": outcome,
            "order": int(row["attempt_order"]),
            "elapsed_ms": _number(row["elapsed_ms"], zero_allowed=False, field="elapsed_ms"),
            "edit_actions": _number(row["edit_actions"], zero_allowed=True, field="edit_actions"),
        }
        if evidence_dir is not None:
            expected_start = None
            if require_render_receipts:
                expected_start = cases[row["case_id"]].display_png_hashes.get(row["side"])
                if expected_start is None:
                    raise InvalidReview("missing committed starting PNG digest")
            verify_task_receipts(evidence_dir, row, expected_start_png_sha256=expected_start)
    if tasks.keys() != expected:
        raise InvalidReview("missing tasks; record SKIP explicitly")
    for case_id in cases:
        orders = sorted(
            tasks[(case_id, side)]["order"]
            for side in SIDES
            if tasks[(case_id, side)]["outcome"] != "SKIP"
        )
        if orders != list(range(1, len(orders) + 1)):
            raise InvalidReview("attempt order must be consecutive within each pair")
    return operator, tasks


def read_tasks(key: Path, path: Path):
    cases, _, pack_id = _bound_key(key)
    return _parse_sheet(path, cases, pack_id)


def report(
    key: Path,
    sheets: list[Path],
    output: Path,
    *,
    evidence_dir: Path | None = None,
    require_render_receipts: bool = False,
) -> dict:
    """Report descriptive matched task costs, not estimates or quality claims."""
    if require_render_receipts and evidence_dir is None:
        raise InvalidReview("render receipt verification requires --evidence-dir")
    if not 1 <= len(sheets) <= MAX_BALLOTS:
        raise InvalidReview("supply one or more complete operator sheets")
    cases, key_digest, pack_id = _bound_key(key)
    operators = set()
    counts = {method: Counter() for method in METHODS}
    outcomes = Counter()
    first_attempt = Counter()
    attempted_effort = {method: Counter() for method in METHODS}
    differences = {metric: defaultdict(list) for metric in EFFORT}
    for path in sheets:
        operator, tasks = _parse_sheet(
            path, cases, pack_id, evidence_dir, require_render_receipts=require_render_receipts
        )
        if operator in operators:
            raise InvalidReview("duplicate operator sheet")
        operators.add(operator)
        for case_id, case in cases.items():
            pair = {case.methods[s]: tasks[(case_id, s)] for s in SIDES}
            for method, task in pair.items():
                counts[method][task["outcome"]] += 1
                if task["outcome"] != "SKIP":
                    attempted_effort[method]["attempts"] += 1
                    for metric in EFFORT:
                        attempted_effort[method][metric + "_sum"] += task[metric]
                if task.get("order") == 1:
                    first_attempt[method] += 1
            baseline, candidate = (pair[method] for method in METHODS)
            baseline_done = baseline["outcome"] == "COMPLETED"
            candidate_done = candidate["outcome"] == "COMPLETED"
            if baseline_done and candidate_done:
                outcomes["both_completed"] += 1
                for metric in EFFORT:
                    differences[metric][case_id].append(candidate[metric] - baseline[metric])
            elif baseline_done:
                outcomes["baseline_only"] += 1
            elif candidate_done:
                outcomes["candidate_only"] += 1
            else:
                outcomes["neither_completed"] += 1
    attempted = sum(attempted_effort[method]["attempts"] for method in METHODS)
    verification = "SYNTAX_ONLY"
    if evidence_dir is not None:
        verification = "FILE_BYTES_AND_TRACE_FIELDS" if attempted else "NO_ATTEMPTS"
        if attempted and require_render_receipts:
            verification = "PACK_BOUND_PNG_BYTES_AND_TRACE_FIELDS"
    result = {
        "receipt_verification": verification,
        "verified_attempts": attempted if evidence_dir is not None else 0,
        "pack_id": pack_id,
        "reveal_key_sha256": key_digest,
        "cases": len(cases),
        "operator_sheets": len(operators),
        "pairs": len(cases) * len(operators),
        "pipelines": {
            method: {outcome: counts[method][outcome] for outcome in OUTCOMES} for method in METHODS
        },
        "pair_outcomes": {
            name: outcomes[name]
            for name in ("both_completed", "baseline_only", "candidate_only", "neither_completed")
        },
        "first_attempt_counts": {method: first_attempt[method] for method in METHODS},
        "attempted_effort": {
            method: {
                name: attempted_effort[method][name]
                for name in ("attempts", "elapsed_ms_sum", "edit_actions_sum")
            }
            for method in METHODS
        },
        "paired_effort": {
            metric: {
                "comparable_pairs": sum(map(len, by_case.values())),
                "comparable_cases": len(by_case),
                "case_weighted_delta": round(fmean(map(fmean, by_case.values())), 3)
                if by_case
                else None,
            }
            for metric, by_case in differences.items()
        },
        "limits": [
            "Self-reported task records; receipt verification does not attest human authorship.",
            (
                "Render receipt mode decodes start/final PNGs and binds start PNG to the pack; "
                "it does not prove snapshot-to-render execution or semantic validity."
                if require_render_receipts
                else "File mode checks bytes and trace fields, not snapshot or PNG validity."
            ),
            "Completion requires separate review of the final PNG and retained task trace.",
            "Only both-completed pairs contribute to candidate-minus-baseline cost deltas.",
            "Attempted effort totals include failed attempts; denominators can differ.",
            "Different editors or attempt orders may affect elapsed time and action counts.",
            "Operator tokens do not establish independent humans; no quality or release claim.",
        ],
    }
    with output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    blank = sub.add_parser("prepare")
    summary = sub.add_parser("report")
    for command in (blank, summary):
        command.add_argument("--key", required=True, type=Path)
        command.add_argument("--output", required=True, type=Path)
    blank.add_argument("--operator-id", required=True)
    summary.add_argument("--tasks", required=True, action="append", type=Path)
    summary.add_argument("--evidence-dir", type=Path)
    summary.add_argument(
        "--require-render-receipts",
        action="store_true",
        help="also verify pack-bound start.png and decode every retained start/final PNG",
    )
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.key, args.operator_id, args.output)
        else:
            report(
                args.key,
                args.tasks,
                args.output,
                evidence_dir=args.evidence_dir,
                require_render_receipts=args.require_render_receipts,
            )
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(2, f"editing study rejected: {exc}\n")


if __name__ == "__main__":
    main()
