"""Exercise the pinned manifest gate without hosted artifact downloads."""

import hashlib
import json
import zipfile

import pytest
from test_compare_template_benchmarks import pack

from scripts.compare_template_benchmarks import _CASES, _SUMMARY, _rows, _summary
from scripts.verify_template_benchmark_reference import verify


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


@pytest.fixture
def evidence(tmp_path):
    archive = tmp_path / "source.zip"
    pin = pack(archive)
    root = tmp_path / "benchmark"
    with zipfile.ZipFile(archive) as source:
        source.extractall(root)
    reference = {
        "schema_version": 1,
        "scope": "synthetic_benchmark_reference_only",
        "source_artifact_id": 1,
        "source_archive_sha256": pin,
        "run_identity": (root / "run_identity.txt").read_text().splitlines(),
        "cohorts": {},
    }
    for prefix, name in (("", "regression"), ("challenge/", "challenge")):
        rows, times = _rows((root / (prefix + _CASES)).read_text())
        summary, timing = _summary((root / (prefix + _SUMMARY)).read_text(), times, name)
        reference["cohorts"][name] = {
            "cases": 60,
            "dataset_sha256": summary["dataset_sha256"],
            "rows_sha256": digest(rows),
            "summary_sha256": digest(summary),
            "reference_ms": timing,
        }
    path = tmp_path / "reference.json"
    path.write_text(json.dumps(reference))
    return path, hashlib.sha256(path.read_bytes()).hexdigest(), root


def test_valid_and_timing_only_change(evidence):
    path, pin, root = evidence
    for prefix in ("", "challenge/"):
        csv_path = root / (prefix + _CASES)
        csv_path.write_text(csv_path.read_text().replace(",20,", ",30,"))
        summary_path = root / (prefix + _SUMMARY)
        summary = json.loads(summary_path.read_text())
        summary["pipelines"]["template_brand_candidate"]["render"]["latency_ms"] = {
            "p50": 30,
            "p95": 30,
        }
        summary_path.write_text(json.dumps(summary))
    report = verify(path, pin, root, "c" * 40, "b" * 40)
    assert report["matched_png_hash_fields"] == 240
    assert report["timing_is_release_gate"] is False
    assert report["cohorts"]["challenge"]["candidate_ms"]["template_brand_candidate"]["p50"] == 30


@pytest.mark.parametrize(
    "defect",
    ["pin", "source", "checkout", "environment", "rows", "summary", "repeat", "missing", "symlink"],
)
def test_reject_drift(evidence, defect):
    path, pin, root = evidence
    source, checkout = "c" * 40, "b" * 40
    if defect == "pin":
        pin = "0" * 64
    elif defect == "source":
        source = "d" * 40
    elif defect == "checkout":
        checkout = "d" * 40
    elif defect == "environment":
        p = root / "run_identity.txt"
        p.write_text(p.read_text().replace("3.12.16", "3.13.5"))
    elif defect == "rows":
        p = root / _CASES
        p.write_text(p.read_text().replace("a" * 64, "b" * 64, 1))
    elif defect == "summary":
        p = root / _SUMMARY
        value = json.loads(p.read_text())
        value["extra"] = True
        p.write_text(json.dumps(value))
    elif defect == "repeat":
        p = root / "challenge/template_brand_profile.json"
        p.write_text(p.read_text().replace("true", "false"))
    elif defect == "missing":
        (root / _CASES).unlink()
    elif defect == "symlink":
        p = root / _CASES
        moved = root.parent / "moved.csv"
        p.rename(moved)
        p.symlink_to(moved)
    with pytest.raises(ValueError):
        verify(path, pin, root, source, checkout)
