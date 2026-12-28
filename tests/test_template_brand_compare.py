import csv
import json

import pytest

from evals.template_brand_compare import compare_reports, load_report


def report(latency="1.0"):
    return {
        "dataset_id": "challenge",
        "dataset_sha256": "digest",
        "brand_binding": {"digest": "brand"},
        "font_profile": {"fingerprint": "font"},
        "case_count": 2,
        "pipelines": {
            "fixed_template_baseline": {"render": {"timing_scope": "svg_plus_png_rasterization"}},
            "template_brand_candidate": {"render": {"timing_scope": "pillow_png_composition"}},
        },
        "rows": [
            {"case_id": key, "candidate_png_sha256": key, "candidate_latency_ms": latency}
            for key in ("a", "b")
        ],
    }


def test_reordered_identical_cases_and_changed_latency_are_comparable():
    before, after = report(), report("2.0")
    after["rows"].reverse()
    assert compare_reports(before, after) == {
        "comparable": True,
        "case_count": 2,
        "differences": [],
    }


@pytest.mark.parametrize("field", ["dataset_sha256", "brand_binding", "font_profile", "pipelines"])
def test_identity_or_render_scope_mismatch_is_rejected(field):
    before, after = report(), report()
    after[field] = "different"
    assert compare_reports(before, after)["comparable"] is False


def test_png_drift_is_reported_by_case():
    before, after = report(), report()
    after["rows"][0]["candidate_png_sha256"] = "changed"
    result = compare_reports(before, after)
    assert not result["comparable"]
    assert "case:a:candidate_png_sha256" in result["differences"]


@pytest.mark.parametrize("defect", ["duplicate", "missing", "extra_column"])
def test_incomplete_or_changed_case_schema_fails_closed(defect):
    before, after = report(), report()
    if defect == "duplicate":
        after["rows"][1]["case_id"] = "a"
    elif defect == "missing":
        after["rows"].pop()
    else:
        after["rows"][0]["new_check"] = "True"
    assert not compare_reports(before, after)["comparable"]


def test_saved_reports_can_be_compared(tmp_path):
    source = report()
    rows = source.pop("rows")
    summary_path = tmp_path / "template_brand_benchmark_summary.json"
    cases_path = tmp_path / "template_brand_benchmark_cases.csv"
    summary_path.write_text(json.dumps(source), encoding="utf-8")
    with cases_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    loaded = load_report(tmp_path)
    assert compare_reports(loaded, loaded)["comparable"]


@pytest.mark.parametrize("body", ["case_id,case_id\na,b\n", "case_id,check\na\n", "case_id\na,b\n"])
def test_invalid_saved_csv_is_rejected(tmp_path, body):
    (tmp_path / "template_brand_benchmark_summary.json").write_text("{}", encoding="utf-8")
    (tmp_path / "template_brand_benchmark_cases.csv").write_text(body, encoding="utf-8")
    with pytest.raises(ValueError, match="invalid case CSV"):
        load_report(tmp_path)
