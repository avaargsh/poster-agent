"""Paired synthetic evaluation for the fixed-template and brand-template paths."""

import hashlib
import json
from collections import Counter
from dataclasses import replace
from io import BytesIO

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

from app.designs.brand_kit import BrandKit, BrandPalette
from app.designs.font_profile import FontProfile
from app.designs.models import BrandPolicy
from evals.template_brand_benchmark import build_cases, run_benchmark, write_report


@pytest.fixture
def brand_face():
    chars = "新品立即选购ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789¥. "
    mapping = {ord(char): f"uni{ord(char):04X}" for char in chars}
    order = [".notdef", *mapping.values()]
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap(mapping)
    glyphs = {}
    for name in order:
        pen = TTGlyphPen(None)
        if name != mapping[32]:
            pen.moveTo((0, -100))
            pen.lineTo((500, -100))
            pen.lineTo((500, 750))
            pen.lineTo((0, 750))
            pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (600, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Noto Sans CJK SC", "styleName": "Bold"})
    builder.setupOS2(usWeightClass=700)
    builder.setupPost()
    stream = BytesIO()
    builder.save(stream)
    raw = stream.getvalue()
    return FontProfile(raw, hashlib.sha256(raw).hexdigest(), 0, "Noto Sans CJK SC", 700)


@pytest.fixture
def kit():
    return BrandKit(
        brand_id="fixture-brand",
        version=1,
        palette=BrandPalette(background="#ffffff", foreground="#172554", accent="#991b1b"),
        font_family="Noto Sans CJK SC",
        font_weights=(700,),
        logo=None,
    )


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


@pytest.mark.parametrize(
    ("defect", "message"),
    [
        ("empty", "exactly 30 briefs"),
        ("duplicate_id", "unique case IDs"),
        ("unpaired", "one A and one B"),
        ("unbalanced", "10 cases per template"),
    ],
)
def test_rejects_invalid_case_manifest_before_rendering(
    brand_face, kit, monkeypatch, defect, message
):
    cases = list(build_cases())
    if defect == "empty":
        cases = []
    elif defect == "duplicate_id":
        cases[1] = replace(cases[1], case_id=cases[0].case_id)
    elif defect == "unpaired":
        cases[1] = replace(cases[1], variant="A")
        cases[2] = replace(cases[2], variant="B")
    else:
        cases[0] = replace(cases[0], template_pin=cases[1].template_pin)

    def unexpected_render(*args, **kwargs):
        pytest.fail("invalid case manifest reached the renderer")

    monkeypatch.setattr("evals.template_brand_benchmark._run_baseline", unexpected_render)
    with pytest.raises(ValueError, match=message):
        run_benchmark(brand_face, BrandPolicy(kit=kit, pin=kit.binding), cases=tuple(cases))
