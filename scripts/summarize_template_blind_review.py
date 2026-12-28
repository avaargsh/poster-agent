"""Validate offline A/B review sheets and summarize a single revealed batch."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from statistics import fmean

MAX_FILE_BYTES = 256 * 1024
MAX_CASES = 200
MAX_BALLOTS = 30
METRICS = ("title", "price", "CTA", "composition", "edits_needed")
SIDES = ("A", "B")
METHODS = ("baseline", "candidate")
FIELDS = [
    "case_id",
    *(f"{metric}_{side}" for metric in METRICS for side in SIDES),
    "preference",
    "notes",
]


BOUND_FIELDS = ["pack_id", *FIELDS]


class InvalidReview(ValueError):
    """A key or ballot is not eligible for a pairwise comparison."""


@dataclass(frozen=True)
class Case:
    case_id: str
    source_case: str
    layout: str
    methods: dict[str, str]
    display_png_hashes: dict[str, str] = field(default_factory=dict)


def _read(path: Path) -> str:
    if not path.is_file():
        raise InvalidReview("input must be a regular file")
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if not data or len(data) > MAX_FILE_BYTES:
        raise InvalidReview("input is empty or too large")
    return data.decode("utf-8-sig")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidReview("reveal key contains duplicate JSON fields")
        result[key] = value
    return result


def _identifier(value):
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", value)


def derive_pack_id(payload: dict) -> str:
    """Commit to the displayed images and hidden mapping using a private nonce."""
    nonce = payload.get("pack_nonce")
    source_tree = payload.get("source_tree")
    if type(nonce) is not str or not re.fullmatch(r"[0-9a-f]{32}", nonce):
        raise InvalidReview("reveal key has an invalid pack nonce")
    if type(source_tree) is not str or not re.fullmatch(r"[0-9a-f]{40}", source_tree):
        raise InvalidReview("reveal key has an invalid source tree")
    entries = []
    for case in sorted(payload["cases"], key=lambda r: r["case"]):
        pair = []
        for side in SIDES:
            entry = case["images"][side]
            digest = entry.get("display_png")
            if type(digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise InvalidReview("reveal key lacks a valid display PNG digest")
            pair.append([entry["pipeline"], digest])
        entries.append([case["case"], case["source_case"], case["layout"], pair])
    canonical = json.dumps([2, nonce, source_tree, entries], separators=(",", ":")).encode()
    return "PRV2-" + hashlib.sha256(canonical).hexdigest()[:24]


def read_key(path: Path) -> tuple[dict[str, Case], str, str | None]:
    raw = _read(path)
    payload = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(payload, dict):
        raise InvalidReview("reveal key must be a JSON object")
    rows = payload.get("cases")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CASES:
        raise InvalidReview("reveal key has no valid case list")
    cases = {}
    source_cases = set()
    for row in rows:
        if not isinstance(row, dict):
            raise InvalidReview("invalid reveal case")
        case_id, source_case, layout = (row.get(k) for k in ("case", "source_case", "layout"))
        if (
            not all(_identifier(v) for v in (case_id, source_case, layout))
            or case_id in cases
            or source_case in source_cases
        ):
            raise InvalidReview("duplicate or invalid reveal case identity")
        images = row.get("images")
        if not isinstance(images, dict) or set(images) != set(SIDES):
            raise InvalidReview("reveal key must have exactly one A and one B")
        methods = {}
        display_png_hashes = {}
        for side in SIDES:
            image = images[side]
            method = image.get("pipeline") if isinstance(image, dict) else None
            if method not in METHODS:
                raise InvalidReview("unknown rendering method in reveal key")
            methods[side] = method
            digest = image.get("display_png")
            if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
                display_png_hashes[side] = digest
        if set(methods.values()) != set(METHODS):
            raise InvalidReview("each case must compare one baseline and one candidate")
        cases[case_id] = Case(case_id, source_case, layout, methods, display_png_hashes)
        source_cases.add(source_case)
    pack_id = payload.get("pack_id")
    if "pack_id" in payload or "pack_nonce" in payload:
        if pack_id != derive_pack_id(payload):
            raise InvalidReview("reveal key does not match the pack commitment")
    return cases, hashlib.sha256(raw.encode()).hexdigest(), pack_id


def read_ballot(
    path: Path,
    cases: dict[str, Case],
    *,
    pack_id: str | None = None,
    allow_legacy_unbound: bool = False,
) -> dict[str, dict]:
    reader = csv.DictReader(io.StringIO(_read(path), newline=""), strict=True)
    bound = reader.fieldnames == BOUND_FIELDS
    if not bound and reader.fieldnames != FIELDS:
        raise InvalidReview("CSV columns do not match the blank review sheet")
    if bound and pack_id is None:
        raise InvalidReview("bound sheet requires its matching committed reveal key")
    if not bound and not allow_legacy_unbound:
        raise InvalidReview("unbound sheet requires explicit --allow-legacy-unbound")
    result = {}
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise InvalidReview(f"CSV line {reader.line_num}: wrong number of columns")
        if bound and row["pack_id"].strip() != pack_id:
            raise InvalidReview(f"CSV line {reader.line_num}: wrong review pack")
        case_id = row["case_id"].strip()
        if case_id not in cases or case_id in result:
            raise InvalidReview(f"CSV line {reader.line_num}: unknown or duplicate case")
        choice = row["preference"].strip().upper()
        if choice not in {"A", "B", "TIE", "SKIP"}:
            raise InvalidReview(f"{case_id}: preference must be A, B, TIE or SKIP")
        scores = {}
        for metric in METRICS:
            for side in SIDES:
                field = f"{metric}_{side}"
                value = row[field].strip()
                if choice == "SKIP" or (metric == "edits_needed" and not value):
                    if choice == "SKIP" and value:
                        raise InvalidReview(f"{case_id}: a skipped case must have blank scores")
                    scores[field] = None
                else:
                    regex = r"0|[1-9][0-9]{0,3}" if metric == "edits_needed" else r"[1-5]"
                    if not re.fullmatch(regex, value):
                        raise InvalidReview(f"{case_id}: invalid {field}")
                    scores[field] = int(value)
        # Free-text comments are intentionally not copied into exports.
        result[case_id] = {"choice": choice, "scores": scores}
    if result.keys() != cases.keys():
        raise InvalidReview("ballot is missing one or more cases; use SKIP explicitly")
    return result


def summarize(cases: dict[str, Case], ballots: list[dict]) -> dict:
    if not 1 <= len(ballots) <= MAX_BALLOTS:
        raise InvalidReview("supply at least one completed ballot")
    by_case = {}
    overall_votes = Counter()
    case_level = {metric: [] for metric in METRICS}
    for case_id, case in cases.items():
        votes = Counter()
        differences = {metric: [] for metric in METRICS}
        side = {method: letter for letter, method in case.methods.items()}
        for b in ballots:
            entry = b[case_id]
            choice = entry["choice"]
            votes[case.methods.get(choice, choice.lower())] += 1
            if choice == "SKIP":
                continue
            for metric in METRICS:
                new = entry["scores"][f"{metric}_{side['candidate']}"]
                old = entry["scores"][f"{metric}_{side['baseline']}"]
                if new is not None and old is not None:
                    differences[metric].append(new - old)
        means = {}
        for metric, values in differences.items():
            mean = fmean(values) if values else None
            if mean is not None:
                case_level[metric].append(mean)
            means[metric] = {
                "rated_pairs": len(values),
                "delta": round(mean, 3) if mean is not None else None,
            }
        by_case[case_id] = {
            "source_case": case.source_case,
            "layout": case.layout,
            "votes": dict(votes),
            "candidate_minus_baseline": means,
        }
        overall_votes.update(votes)
    return {
        "review_sheets": len(ballots),
        "cases": len(cases),
        "votes": {k: overall_votes[k] for k in (*METHODS, "tie", "skip")},
        "candidate_minus_baseline": {
            metric: {
                "rated_cases": len(values),
                "case_weighted_delta": round(fmean(values), 3) if values else None,
            }
            for metric, values in case_level.items()
        },
        "by_case": by_case,
        "limits": [
            "Descriptive results only, not statistically independent votes or a production claim.",
            "Positive deltas favor the candidate for readability and composition; "
            "negative deltas favor it for estimated edits.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--review", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--allow-legacy-unbound",
        action="store_true",
        help="accept old CSVs only after manually verifying their source pack",
    )
    args = parser.parse_args()
    try:
        if len(args.review) > MAX_BALLOTS or len({p.resolve() for p in args.review}) != len(
            args.review
        ):
            raise InvalidReview("too many ballots or the same file was supplied twice")
        cases, key_digest, pack_id = read_key(args.key)
        result = summarize(
            cases,
            [
                read_ballot(
                    path, cases, pack_id=pack_id, allow_legacy_unbound=args.allow_legacy_unbound
                )
                for path in args.review
            ],
        )
        body = (
            json.dumps(
                result
                | {
                    "reveal_key_sha256": key_digest,
                    "pack_id": pack_id,
                    "legacy_unbound_allowed": args.allow_legacy_unbound,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )
        with args.output.open("x", encoding="utf-8") as output:
            output.write(body)
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(2, f"blind review rejected: {exc}\n")


if __name__ == "__main__":
    main()
