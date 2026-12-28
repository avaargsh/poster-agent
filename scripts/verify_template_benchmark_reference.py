"""Verify freshly generated synthetic benchmark records against a pinned manifest."""

import argparse
import hashlib
import json
from pathlib import Path

from scripts.compare_template_benchmarks import (
    _CASES,
    _MEMBERS,
    _PREFIXES,
    _PROFILE,
    _SUMMARY,
    _identity,
    _json,
    _rows,
    _summary,
)


def _read(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing or unsafe evidence file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("oversized evidence file")
    return data


def _digest(value) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def verify(reference: Path, pin: str, root: Path, source: str, checkout: str) -> dict:
    try:
        raw = _read(reference, 64 * 1024)
        if hashlib.sha256(raw).hexdigest() != pin:
            raise ValueError("reference digest mismatch")
        manifest = _json(raw)
        if (
            type(manifest["schema_version"]) is not int
            or manifest["schema_version"] != 1
            or manifest["scope"] != "synthetic_benchmark_reference_only"
            or set(manifest["cohorts"]) != {"regression", "challenge"}
        ):
            raise ValueError("invalid reference contract")
        if root.is_symlink() or not root.is_dir() or (root / "challenge").is_symlink():
            raise ValueError("unsafe benchmark directory")
        files = {name: _read(root / name, 2 * 1024 * 1024).decode() for name in _MEMBERS}
        actual_source, env = _identity(files)
        historical_source, historical_env = _identity(
            {"run_identity.txt": "\n".join(manifest["run_identity"])}
        )
        if actual_source != source or files["run_identity.txt"].splitlines()[0] != (
            f"checked_out={checkout}"
        ):
            raise ValueError("candidate source or checkout mismatch")
        if env != historical_env:
            raise ValueError("recorded runtime identity differs")
        cohorts = {}
        for prefix, name in zip(_PREFIXES, ("regression", "challenge"), strict=True):
            expected = manifest["cohorts"][name]
            rows, times = _rows(files[prefix + _CASES])
            summary, timings = _summary(files[prefix + _SUMMARY], times, name)
            if (
                expected["cases"] != len(rows)
                or expected["dataset_sha256"] != summary["dataset_sha256"]
                or expected["rows_sha256"] != _digest(rows)
                or expected["summary_sha256"] != _digest(summary)
            ):
                raise ValueError(f"{name} non-latency reference mismatch")
            if prefix:
                profile = _json(files[_PROFILE])
                if (
                    profile["repeat_matches"] is not True
                    or profile["dataset_sha256"] != summary["dataset_sha256"]
                ):
                    raise ValueError("profile repeat or dataset mismatch")
            cohorts[name] = {
                "cases": len(rows),
                "reference_ms": expected["reference_ms"],
                "candidate_ms": timings,
            }
    except (KeyError, TypeError, OSError, UnicodeError) as exc:
        raise ValueError("invalid benchmark reference evidence") from exc
    return {
        "scope": "synthetic_benchmark_reference_comparison_only",
        "reference_sha256": pin,
        "reference_source": historical_source,
        "candidate_source": source,
        "candidate_checkout": checkout,
        "matched_png_hash_fields": 240,
        "timing_is_release_gate": False,
        "cohorts": cohorts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--reference-sha256", required=True)
    parser.add_argument("--benchmark-dir", type=Path, required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--checkout", required=True)
    args = parser.parse_args()
    try:
        report = verify(
            args.reference, args.reference_sha256, args.benchmark_dir, args.source, args.checkout
        )
    except ValueError as exc:
        parser.exit(2, f"reference verification rejected: {exc}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
