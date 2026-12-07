"""Independently verify a hosted controlled CPU benchmark ZIP, not execution attestation."""

import argparse
import csv
import hashlib
import io
import json
import re
import stat
import tempfile
import zipfile
from pathlib import Path

from scripts.analyze_controlled_template_tail import analyze_round
from scripts.compare_template_benchmarks import _CASES, _MEMBERS, _json
from scripts.controlled_template_benchmark import schedule, summarize
from scripts.run_controlled_template_benchmark import MANIFEST, PIN, REFERENCE
from scripts.verify_template_benchmark_reference import verify
from scripts.verify_template_raster_diagnostics import inspect_raster_record

_MAX_ARCHIVE = 32 * 1024 * 1024
_MAX_MEMBER = 2 * 1024 * 1024
_RASTER = "experiment/raster_identity.json"
_RESULT = "experiment/controlled_summary.json"


def _equal(actual, expected):
    # JSON equality also distinguishes booleans from numbers.
    return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def verify_archive(
    archive: Path,
    archive_sha256: str,
    manifest: Path,
    manifest_sha256: str,
    *,
    candidate: str,
    checkout: str,
    run_id: int,
    attempt: int,
    rounds: int = 2,
    require_raster_identity: bool = False,
    require_complete_raster_record: bool = False,
    analyze_challenge_tail: bool = False,
) -> dict:
    order = schedule(rounds)
    if (
        not re.fullmatch(r"[0-9a-f]{40}", candidate)
        or not re.fullmatch(r"[0-9a-f]{40}", checkout)
        or candidate == REFERENCE
        or type(run_id) is not int
        or run_id < 1
        or type(attempt) is not int
        or attempt < 1
    ):
        raise ValueError("invalid expected run identity")
    observations = [(f"warmup-{side}", -1, side) for side in ("reference", "candidate")]
    observations += [
        (f"round-{pair}-{side}", pair, side) for pair, sides in enumerate(order) for side in sides
    ]
    expected = {"host_identity.txt", _RESULT}
    for folder, _, _ in observations:
        prefix = f"experiment/{folder}/"
        expected.update(prefix + name for name in ("regression.log", "challenge.log"))
        expected.add(prefix + "verified_summary.json")
        expected.update(prefix + "records/" + name for name in _MEMBERS)

    with archive.open("rb") as stream:
        blob = stream.read(_MAX_ARCHIVE + 1)
    if len(blob) > _MAX_ARCHIVE or hashlib.sha256(blob).hexdigest() != archive_sha256:
        raise ValueError("archive size or digest mismatch")

    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as zipped, tempfile.TemporaryDirectory() as tmp:
            entries = zipped.infolist()
            names = {entry.filename for entry in entries}
            files = {entry.filename for entry in entries if not entry.is_dir()}
            raster_present = _RASTER in files
            if raster_present:
                expected.add(_RASTER)
            if require_raster_identity and not raster_present:
                raise ValueError("missing raster diagnostics")
            if len(names) != len(entries) or files != expected:
                raise ValueError("incomplete, duplicate or unexpected archive members")
            directories = {
                str(parent) + "/" for name in expected for parent in Path(name).parents
            } - {"./"}
            if names - files - directories:
                raise ValueError("unexpected archive directories")
            if (
                any(
                    entry.file_size > _MAX_MEMBER or stat.S_ISLNK(entry.external_attr >> 16)
                    for entry in entries
                )
                or sum(entry.file_size for entry in entries) > _MAX_ARCHIVE
            ):
                raise ValueError("unsafe or oversized archive member")
            root = Path(tmp)
            for name in sorted(files):
                # Only exact allowlisted relative names reach the filesystem.
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zipped.read(name))

            identity = (root / "host_identity.txt").read_text().splitlines()
            if identity[:5] != [
                f"source={candidate}",
                f"reference={REFERENCE}",
                f"workflow_checkout={checkout}",
                f"run_id={run_id}",
                f"run_attempt={attempt}",
            ]:
                raise ValueError("host record identity mismatch")
            raster = _json((root / _RASTER).read_text()) if raster_present else None
            if raster_present and not isinstance(raster, dict):
                raise ValueError("invalid raster diagnostics")
            raster_summary = inspect_raster_record(raster)
            if require_complete_raster_record and raster_summary["status"] != "complete":
                raise ValueError("complete raster diagnostic record required")

            measured = []
            challenge_rows = {}
            for folder, pair, side in observations:
                sha = REFERENCE if side == "reference" else candidate
                directory = root / "experiment" / folder
                records = directory / "records"
                result = verify(manifest, manifest_sha256, records, sha, sha)
                if result["reference_source"] != REFERENCE or not _equal(
                    result, _json((directory / "verified_summary.json").read_text())
                ):
                    raise ValueError("per-observation verified report mismatch")
                if pair < 0:
                    continue
                cohorts = {}
                for name in ("regression", "challenge"):
                    path = records / ("challenge" if name == "challenge" else "") / _CASES
                    rows = list(csv.DictReader(io.StringIO(path.read_text())))
                    cohorts[name] = {
                        row["case_id"]: float(row["candidate_latency_ms"]) for row in rows
                    }
                    if analyze_challenge_tail and name == "challenge":
                        challenge_rows[pair, side] = rows
                measured.append({"round": pair, "side": side, "verified": True, "cohorts": cohorts})
            computed = summarize(measured, rounds)
            computed.update(
                {
                    "execution_mode": "serial_local_subprocesses",
                    "warmup": "host_caches_only",
                    "reference_source": REFERENCE,
                    "candidate_source": candidate,
                }
            )
            if not _equal(computed, _json((root / _RESULT).read_text())):
                raise ValueError("controlled summary disagrees with raw observations")
            tail = None
            if analyze_challenge_tail:
                tail = {
                    "scope": "challenge_per_round_descriptive_only",
                    "baseline_lane_is_context_not_correction": True,
                    "causal_attribution": False,
                    "rounds": [
                        {
                            "round": pair,
                            "order": list(sides),
                            **analyze_round(
                                challenge_rows[pair, "reference"], challenge_rows[pair, "candidate"]
                            ),
                        }
                        for pair, sides in enumerate(order)
                    ],
                }
    except (KeyError, TypeError, UnicodeError, RuntimeError, zipfile.BadZipFile) as exc:
        raise ValueError("invalid controlled archive evidence") from exc

    report = {
        "scope": "controlled_synthetic_archive_verification_only",
        "archive_sha256": archive_sha256,
        "reference_sha256": manifest_sha256,
        "reference_source": REFERENCE,
        "candidate_source": candidate,
        "workflow_checkout": checkout,
        "run_id": run_id,
        "run_attempt": attempt,
        "rounds": rounds,
        "verified_observations_including_warmups": len(observations),
        "matched_recorded_png_hash_fields": 240 * len(observations),
        "raster_diagnostics_present": raster_present,
        "raster_diagnostics": raster_summary,
        "cohorts": computed["cohorts"],
        "common_host_verified": False,
        "timing_is_release_gate": False,
        "model_calls_per_benchmark": 0,
    }
    if tail is not None:
        report["challenge_tail_analysis"] = tail
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--archive-sha256", required=True)
    parser.add_argument("--manifest", type=Path, default=Path(MANIFEST))
    parser.add_argument("--manifest-sha256", default=PIN)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--checkout", required=True)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--attempt", type=int, required=True)
    parser.add_argument("--rounds", type=int, choices=(2, 4, 6), default=2)
    parser.add_argument("--require-raster-identity", action="store_true")
    parser.add_argument("--require-complete-raster-record", action="store_true")
    parser.add_argument("--analyze-challenge-tail", action="store_true")
    args = parser.parse_args()
    try:
        result = verify_archive(
            args.archive,
            args.archive_sha256,
            args.manifest,
            args.manifest_sha256,
            candidate=args.candidate,
            checkout=args.checkout,
            run_id=args.run_id,
            attempt=args.attempt,
            rounds=args.rounds,
            require_raster_identity=args.require_raster_identity,
            require_complete_raster_record=args.require_complete_raster_record,
            analyze_challenge_tail=args.analyze_challenge_tail,
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"controlled archive rejected: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
