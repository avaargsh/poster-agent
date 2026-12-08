"""Paired synthetic evaluation for the fixed-template and brand-template paths."""

import base64
import hashlib
import json
from collections import Counter
from dataclasses import replace
from io import BytesIO

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

from app.designs.brand_kit import BrandKit, BrandPalette
from app.designs.brand_registry import BrandRegistry
from app.designs.commands import CommandBatch, RestoreRevision, SetText
from app.designs.font_profile import FontProfile
from app.designs.models import BrandPolicy
from app.designs.native_template_candidate import compose_native_template_candidate
from app.designs.rendering import render_svg
from app.designs.service import DesignManager
from app.designs.template_catalog import builtin_catalog
from evals.template_brand_benchmark import (
    _embedded_product_matches,
    _run_baseline,
    _run_candidate,
    build_cases,
    run_benchmark,
    write_report,
)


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


@pytest.mark.parametrize(
    ("declaration", "use_entity", "expected"),
    [
        ("", False, True),
        ("<!DOCTYPE svg>", False, False),
        ('<!DOCTYPE svg [<!ENTITY payload "{data}">]>', True, False),
        ('<!DOCTYPE svg SYSTEM "urn:poster-agent:external-dtd">', False, False),
    ],
)
def test_embedded_product_matches_rejects_dtd_and_entities(declaration, use_entity, expected):
    raw = build_cases()[0].product_bytes
    data = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    prefix = declaration.format(data=data)
    href = "&payload;" if use_entity else data
    svg = f'{prefix}<svg xmlns="http://www.w3.org/2000/svg"><image href="{href}"/></svg>'

    assert _embedded_product_matches(svg, raw) is expected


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


@pytest.mark.parametrize("index", range(6))
def test_benchmark_case_reconstructs_persisted_initial_snapshots(
    tmp_path, brand_face, kit, monkeypatch, index
):
    """Check starting-render identity on each layout, not human task outcomes."""
    catalog = builtin_catalog()
    pin = catalog.bindings()[index]
    case = next(case for case in build_cases() if case.template_pin == pin)
    policy = BrandPolicy(kit=kit, pin=kit.binding)
    registry = BrandRegistry((policy,))
    benchmark_svg = []

    def capture_svg(document, *, assets):
        svg = render_svg(document, assets=assets)
        benchmark_svg.append(svg)
        return svg

    # Capture the actual baseline renderer output, without substituting pixels.
    monkeypatch.setattr("evals.template_brand_benchmark.render_svg", capture_svg)
    baseline = _run_baseline(case, brand_face, policy, None)
    candidate = _run_candidate(case, brand_face, policy, catalog)
    assert baseline["baseline_render_ok"] is True
    assert len(benchmark_svg) == 1
    assert candidate["candidate_render_ok"] is True

    native = compose_native_template_candidate(
        catalog,
        pin,
        title=case.title,
        price=case.price,
        product=case.product_bytes,
        cta=case.cta,
        profile=brand_face,
        registry=registry,
        brand_pin=kit.binding,
    )
    assert native.preview.poster.png_sha256 == candidate["candidate_png_sha256"]
    db, assets = tmp_path / "study.sqlite3", tmp_path / "assets"
    manager = DesignManager(db, assets, brand_registry=registry)
    common = dict(
        brand_pin=kit.binding,
        title=case.title,
        price=case.price,
        product_bytes=case.product_bytes,
        cta=case.cta,
    )
    try:
        old = manager.create_branded(**common)
        new = manager.create_confirmed_template_candidate(
            **common,
            template_pin=pin,
            profile=brand_face,
            expected_preview_sha256=native.preview.receipt_sha256,
        )
    finally:
        manager.close()

    reopened = DesignManager(db, assets, brand_registry=registry)
    try:
        repository = reopened.repository()
        legacy = repository.get(old.document_id, revision=1)
        revision = repository.get_versioned_revision(new.document_id, revision=1)
        assert legacy == old and revision.document == new
        assert legacy.revision == new.revision == 1
        assert legacy.facts.price == new.facts.price == case.price
        assert legacy.brand_policy == new.brand_policy == policy
        assert new.source.binding == pin
        assert render_svg(legacy, assets=repository.read_assets(legacy)) == benchmark_svg[0]
        assert revision.preview.png == native.preview.poster.png
        assert hashlib.sha256(revision.preview.png).hexdigest() == candidate["candidate_png_sha256"]
        assert len(revision.binding_sha256) == 64
        for document in (legacy, new):
            title = next(node for node in document.nodes if node.role == "title")
            assert not title.locked
            assert document.asset_refs[0].sha256 == case.product_sha256
    finally:
        reopened.close()


def test_paired_study_common_title_edit_and_restore(tmp_path, brand_face, kit):
    """Exercise the common supported task, not a simulated human timing study."""
    catalog = builtin_catalog()
    case = build_cases()[0]
    policy = BrandPolicy(kit=kit, pin=kit.binding)
    registry = BrandRegistry((policy,))
    native = compose_native_template_candidate(
        catalog,
        case.template_pin,
        title=case.title,
        price=case.price,
        product=case.product_bytes,
        cta=case.cta,
        profile=brand_face,
        registry=registry,
        brand_pin=kit.binding,
    )
    manager = DesignManager(
        tmp_path / "paired.sqlite3", tmp_path / "assets", brand_registry=registry
    )
    common = dict(
        brand_pin=kit.binding,
        title=case.title,
        price=case.price,
        product_bytes=case.product_bytes,
        cta=case.cta,
    )
    try:
        legacy = manager.create_branded(**common)
        candidate = manager.create_confirmed_template_candidate(
            **common,
            template_pin=case.template_pin,
            profile=brand_face,
            expected_preview_sha256=native.preview.receipt_sha256,
        )
        repository = manager.repository()
        root = repository.get_versioned_revision(candidate.document_id, revision=1)
        before_svg = render_svg(legacy, assets=repository.read_assets(legacy))
        target = "新品ABC"

        def title_batch(document):
            title = next(node for node in document.nodes if node.role == "title")
            assert title.plain_text != target
            return CommandBatch(
                command_id="study_edit_01",
                expected_revision=1,
                actor="user",
                operations=[SetText(node_id=title.node_id, text=target)],
            )

        baseline_batch = title_batch(legacy)
        candidate_batch = title_batch(candidate)
        old_edit = repository.execute(legacy.document_id, baseline_batch)
        new_edit = manager.apply_versioned_commands(
            candidate.document_id, candidate_batch, profile=brand_face
        )
        assert not old_edit.replayed and not new_edit.replayed
        for initial, edited in (
            (legacy, old_edit.document),
            (candidate, new_edit.revision.document),
        ):
            assert edited.revision == 2
            assert edited.document_id == initial.document_id
            assert edited.facts == initial.facts
            assert edited.asset_refs == initial.asset_refs
            assert edited.brand_policy == initial.brand_policy
            assert [node for node in edited.nodes if node.role != "title"] == [
                node for node in initial.nodes if node.role != "title"
            ]
            assert next(node for node in edited.nodes if node.role == "title").plain_text == target

        edited_svg = render_svg(old_edit.document, assets=repository.read_assets(old_edit.document))
        assert edited_svg != before_svg
        assert new_edit.revision.preview.png != root.preview.png
        old_replay = repository.execute(legacy.document_id, baseline_batch)
        new_replay = manager.apply_versioned_commands(
            candidate.document_id, candidate_batch, profile=brand_face
        )
        assert old_replay.replayed and old_replay.document == old_edit.document
        assert new_replay.replayed and new_replay.revision == new_edit.revision
        assert repository.get(legacy.document_id).revision == 2
        assert repository.get_versioned_revision(candidate.document_id).document.revision == 2

        restore = CommandBatch(
            command_id="study_restore_01",
            expected_revision=2,
            actor="user",
            operations=[RestoreRevision(revision=1)],
        )
        restored_old = repository.execute(legacy.document_id, restore).document
        restored_new = manager.apply_versioned_commands(
            candidate.document_id, restore, profile=brand_face
        ).revision
        assert restored_old == legacy.model_copy(update={"revision": 3})
        assert restored_new.document == candidate.model_copy(update={"revision": 3})
        assert restored_new.restored_from == 1
        assert restored_new.preview.png == root.preview.png
        assert restored_new.binding_sha256 != root.binding_sha256
        assert render_svg(restored_old, assets=repository.read_assets(restored_old)) == before_svg
        assert repository.get(legacy.document_id, revision=1) == legacy
        assert repository.get_versioned_revision(candidate.document_id, revision=1) == root
    finally:
        manager.close()
