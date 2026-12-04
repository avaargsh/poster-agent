"""Paired synthetic evaluation for the fixed-template and brand-template paths."""

import json
from collections import Counter

import test_design_branded_composite as brand_fixtures

from app.designs.models import BrandPolicy
from evals.template_brand_benchmark import build_cases, run_benchmark, write_report

brand_face = brand_fixtures.brand_face
kit = brand_fixtures.kit


def test_dataset_is_thirty_briefs_with_two_variants_balanced_over_six_templates():
    cases = build_cases()

    assert len(cases) == 60
    assert len({case.brief_id for case in cases}) == 30
    assert Counter(case.variant for case in cases) == {"A": 30, "B": 30}
    assert Counter(case.template_pin.template_id for case in cases) == {
        "hero-square-layout2": 10,
        "hero-portrait-layout2": 10,
        "split-square-layout2": 10,
        "split-portrait-layout2": 10,
        "offer-square-layout2": 10,
        "offer-portrait-layout2": 10,
    }


def test_benchmark_runs_both_real_code_paths_and_keeps_unmeasured_metrics_unknown(brand_face, kit):
    policy = BrandPolicy(kit=kit, pin=kit.binding)

    report = run_benchmark(brand_face, policy)

    assert report["case_count"] == 60
    assert report["unique_briefs"] == 30
    assert report["variants_per_brief"] == 2
    assert report["model_calls"] == 0
    assert report["measurement_limits"]["manual_correction_steps"] is None
    assert report["measurement_limits"]["real_ocr_accuracy"] is None

    baseline = report["pipelines"]["fixed_template_baseline"]
    candidate = report["pipelines"]["template_brand_candidate"]
    assert baseline["slot_validity"]["passed"] == 60
    assert baseline["brand_compliance"]["passed"] == 60
    assert baseline["protected_invariants"]["passed"] == 60
    assert baseline["text_overflow"]["overflow_cases"] == 0
    assert candidate["slot_validity"]["passed"] == 60
    assert candidate["brand_compliance"]["passed"] == 60
    assert candidate["protected_invariants"]["passed"] == 60
    assert candidate["text_overflow"]["overflow_cases"] == 0
    assert candidate["render"]["png_count"] == 60
    assert baseline["render"]["png_count"] == 0  # Unit run does not install optional CairoSVG.
    assert report["candidate_template_distribution"] == {
        "hero-square-layout2": 10,
        "hero-portrait-layout2": 10,
        "split-square-layout2": 10,
        "split-portrait-layout2": 10,
        "offer-square-layout2": 10,
        "offer-portrait-layout2": 10,
    }
    assert all(row["candidate_png_sha256"] for row in report["rows"])
    assert all(row["baseline_error"] is None for row in report["rows"])
    assert all(row["candidate_error"] is None for row in report["rows"])


def test_report_writer_emits_machine_readable_summary_and_case_csv(tmp_path, brand_face, kit):
    report = run_benchmark(brand_face, BrandPolicy(kit=kit, pin=kit.binding))

    summary_path, cases_path = write_report(report, tmp_path)

    saved = json.loads(summary_path.read_text(encoding="utf-8"))
    assert saved["dataset_sha256"] == report["dataset_sha256"]
    assert saved["case_count"] == 60
    assert len(cases_path.read_text(encoding="utf-8").splitlines()) == 61
