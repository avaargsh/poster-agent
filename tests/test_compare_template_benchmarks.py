import csv
import hashlib
import io
import json
import zipfile

import pytest

from scripts.compare_template_benchmarks import compare


def pack(path, defect=None):
    sha = "a" * 64
    with zipfile.ZipFile(path, "w") as archive:
        identity = [
            f"checked_out={'b' * 40}",
            f"source={'c' * 40}",
            f"{sha}  uv.lock",
            f"{sha}  /usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            f"{sha}  docs/examples/brand-registry.synthetic.json",
            "Python 3.12.16",
            "CairoSVG 2.9.1 Pillow 13.0.0",
        ]
        if defect == "runtime":
            identity[5] = "Python 3.13.5"
        if defect == "missing_identity":
            del identity[2]
        archive.writestr("run_identity.txt", "\n".join(identity) + "\n")
        for prefix in ("", "challenge/"):
            rows = [
                dict(
                    case_id=str(i),
                    baseline_render_ok="True",
                    candidate_render_ok="True",
                    baseline_png_sha256=sha,
                    candidate_png_sha256=sha,
                    baseline_latency_ms="10",
                    candidate_latency_ms="20",
                    candidate_error="",
                )
                for i in range(60)
            ]
            if defect == "duplicate":
                rows[-1]["case_id"] = "0"
            if defect == "digest":
                rows[0]["candidate_png_sha256"] = "b" * 64
            if defect == "failed":
                rows[0]["candidate_render_ok"] = "False"
            if defect == "latency":
                rows[0]["candidate_latency_ms"] = "NaN"
            stream = io.StringIO()
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
            archive.writestr(prefix + "template_brand_benchmark_cases.csv", stream.getvalue())
            summary = dict(
                schema_version="1.0",
                dataset_kind="synthetic_only",
                dataset_id=(
                    "poster-agent/template-brand-challenge-v1"
                    if prefix
                    else "poster-agent/template-brand-paired-synthetic-v1"
                ),
                case_count=60,
                dataset_sha256=sha,
                model_calls=0,
                measurement_limits=dict(
                    manual_correction_steps=None,
                    production_latency=None,
                    real_ocr_accuracy=None,
                    real_vlm_quality=None,
                ),
                pipelines={
                    name: {
                        "render": {
                            "successes": 60,
                            "png_count": 60,
                            "latency_ms": {"p50": value, "p95": value},
                        }
                    }
                    for name, value in (
                        ("fixed_template_baseline", 10),
                        ("template_brand_candidate", 20),
                    )
                },
            )
            if defect == "model":
                summary["model_calls"] = 1
            if defect == "summary_latency":
                summary["pipelines"]["template_brand_candidate"]["render"]["latency_ms"]["p95"] = 21
            if defect == "dataset_kind":
                summary["dataset_kind"] = "production"
            raw = json.dumps(summary)
            if defect == "duplicate_json":
                raw = '{"model_calls": 1,' + raw[1:]
            archive.writestr(prefix + "template_brand_benchmark_summary.json", raw)
        archive.writestr(
            "challenge/template_brand_profile.json",
            json.dumps({"dataset_sha256": sha, "repeat_matches": defect != "repeat"}),
        )
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_matching(tmp_path):
    a, b = tmp_path / "a.zip", tmp_path / "b.zip"
    result = compare(a, pack(a), b, pack(b))
    assert result["matched_png_hash_fields"] == 240
    assert result["timing_is_release_gate"] is False


@pytest.mark.parametrize(
    "defect", ["runtime", "duplicate", "digest", "failed", "latency", "model", "repeat"]
)
def test_reject(tmp_path, defect):
    a, b = tmp_path / "a.zip", tmp_path / "b.zip"
    with pytest.raises(ValueError):
        compare(a, pack(a), b, pack(b, defect))


@pytest.mark.parametrize(
    "defect", ["missing_identity", "duplicate_json", "summary_latency", "dataset_kind"]
)
def test_reject_matching_invalid_archives(tmp_path, defect):
    a, b = tmp_path / "a.zip", tmp_path / "b.zip"
    with pytest.raises(ValueError):
        compare(a, pack(a, defect), b, pack(b, defect))


def test_pin(tmp_path):
    a, b = tmp_path / "a.zip", tmp_path / "b.zip"
    pack(a)
    with pytest.raises(ValueError, match="digest"):
        compare(a, "0" * 64, b, pack(b))
