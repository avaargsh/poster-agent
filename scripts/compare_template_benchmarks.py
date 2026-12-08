"""Compare pinned synthetic benchmark archives, without asserting timing causality."""

import argparse
import csv
import hashlib
import io
import json
import math
import re
import zipfile
from pathlib import Path

_PREFIXES = ("", "challenge/")
_SIDES = ("baseline", "candidate")
_PIPELINES = ("fixed_template_baseline", "template_brand_candidate")
_CASES = "template_brand_benchmark_cases.csv"
_SUMMARY = "template_brand_benchmark_summary.json"
_PROFILE = "challenge/template_brand_profile.json"
_MEMBERS = {"run_identity.txt", _PROFILE} | {
    prefix + name for prefix in _PREFIXES for name in (_CASES, _SUMMARY)
}


def _load(path, pin):
    with path.open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("archive size or digest mismatch")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) != len(_MEMBERS) or {x.filename for x in entries} != _MEMBERS:
            raise ValueError("unexpected or duplicate archive members")
        if any(x.file_size > 2 * 1024 * 1024 for x in entries):
            raise ValueError("oversized archive member")
        return {name: archive.read(name).decode("utf-8") for name in _MEMBERS}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _json(raw):
    def reject_constant(value):
        raise ValueError(f"nonfinite JSON constant: {value}")

    return json.loads(raw, object_pairs_hook=_unique, parse_constant=reject_constant)


def _identity(files):
    lines = files["run_identity.txt"].splitlines()
    if len(lines) != 7 or not re.fullmatch(r"checked_out=[0-9a-f]{40}", lines[0]):
        raise ValueError("invalid checkout identity")
    if not re.fullmatch(r"source=[0-9a-f]{40}", lines[1]):
        raise ValueError("invalid source identity")
    for line, path in zip(
        lines[2:5],
        (
            "uv.lock",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "docs/examples/brand-registry.synthetic.json",
        ),
        strict=True,
    ):
        if not re.fullmatch(r"[0-9a-f]{64}  " + re.escape(path), line):
            raise ValueError("invalid environment file identity")
    if not re.fullmatch(r"Python [0-9]+\.[0-9]+\.[0-9]+", lines[5]) or not re.fullmatch(
        r"CairoSVG [0-9.]+ Pillow [0-9.]+", lines[6]
    ):
        raise ValueError("invalid environment version identity")
    return lines[1][7:], lines[2:]


def _rows(raw):
    reader = csv.DictReader(io.StringIO(raw))
    fields = reader.fieldnames or []
    if len(set(fields)) != len(fields):
        raise ValueError("duplicate CSV fields")
    rows = {}
    latencies = {side: [] for side in _SIDES}
    for row in reader:
        if None in row or None in row.values():
            raise ValueError("invalid CSV row width")
        case = row.get("case_id")
        if not case or case in rows:
            raise ValueError("duplicate or empty case ID")
        for side in _SIDES:
            if row.get(f"{side}_render_ok") != "True" or not re.fullmatch(
                r"[0-9a-f]{64}", row.get(f"{side}_png_sha256", "")
            ):
                raise ValueError("missing successful PNG digest")
            latency = float(row.pop(f"{side}_latency_ms"))
            if not math.isfinite(latency) or latency <= 0:
                raise ValueError("invalid observed latency")
            latencies[side].append(latency)
        rows[case] = row
    if len(rows) != 60:
        raise ValueError("expected 60 distinct cases per cohort")
    return rows, latencies


def _summary(raw, latencies, dataset):
    summary = _json(raw)
    expected_id = (
        "poster-agent/template-brand-challenge-v1"
        if dataset == "challenge"
        else "poster-agent/template-brand-paired-synthetic-v1"
    )
    if (
        summary["schema_version"] != "1.0"
        or summary["dataset_kind"] != "synthetic_only"
        or summary["dataset_id"] != expected_id
        or not re.fullmatch(r"[0-9a-f]{64}", summary["dataset_sha256"])
    ):
        raise ValueError("invalid synthetic dataset identity")
    if summary["case_count"] != 60 or type(summary["model_calls"]) is not int:
        raise ValueError("invalid synthetic summary")
    if summary["model_calls"] != 0 or any(
        summary["measurement_limits"][key] is not None
        for key in (
            "manual_correction_steps",
            "production_latency",
            "real_ocr_accuracy",
            "real_vlm_quality",
        )
    ):
        raise ValueError("unexpected model or human evidence claim")
    timings = {}
    for side, name in zip(_SIDES, _PIPELINES, strict=True):
        render = summary["pipelines"][name]["render"]
        if render["successes"] != 60 or render["png_count"] != 60:
            raise ValueError("incomplete render summary")
        values = render.pop("latency_ms")
        if (
            set(values) != {"p50", "p95"}
            or not all(
                type(v) in (float, int) and math.isfinite(v) and v > 0 for v in values.values()
            )
            or values["p95"] < values["p50"]
        ):
            raise ValueError("invalid latency summary")
        ordered = sorted(latencies[side])
        expected = {
            label: round(ordered[math.ceil(q * len(ordered)) - 1], 3)
            for label, q in (("p50", 0.50), ("p95", 0.95))
        }
        if values != expected:
            raise ValueError("latency summary disagrees with CSV")
        timings[name] = values
    return summary, timings


def compare(reference: Path, reference_sha: str, candidate: Path, candidate_sha: str) -> dict:
    try:
        old, new = _load(reference, reference_sha), _load(candidate, candidate_sha)
        old_source, old_env = _identity(old)
        new_source, new_env = _identity(new)
        if old_env != new_env:
            raise ValueError("recorded runtime identity differs")
        cohorts = {}
        for prefix, name in zip(_PREFIXES, ("regression", "challenge"), strict=True):
            old_rows, old_times = _rows(old[prefix + _CASES])
            new_rows, new_times = _rows(new[prefix + _CASES])
            if old_rows != new_rows:
                raise ValueError(f"{name} non-latency case fields differ")
            a, at = _summary(old[prefix + _SUMMARY], old_times, name)
            b, bt = _summary(new[prefix + _SUMMARY], new_times, name)
            if a != b:
                raise ValueError(f"{name} non-latency summary differs")
            if prefix:
                for files in (old, new):
                    profile = _json(files[_PROFILE])
                    if (
                        profile["repeat_matches"] is not True
                        or profile["dataset_sha256"] != a["dataset_sha256"]
                    ):
                        raise ValueError("profile repeat or dataset mismatch")
            cohorts[name] = {"cases": 60, "reference_ms": at, "candidate_ms": bt}
    except (KeyError, TypeError, zipfile.BadZipFile, csv.Error, UnicodeError) as exc:
        raise ValueError("invalid benchmark archive") from exc
    return {
        "scope": "synthetic_archive_comparison_only",
        "reference_source": old_source,
        "candidate_source": new_source,
        "reference_sha256": reference_sha,
        "candidate_sha256": candidate_sha,
        "matched_png_hash_fields": 240,
        "timing_is_release_gate": False,
        "cohorts": cohorts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--reference-sha256", required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--candidate-sha256", required=True)
    args = parser.parse_args()
    try:
        report = compare(
            args.reference, args.reference_sha256, args.candidate, args.candidate_sha256
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"comparison rejected: {exc}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
