"""M6 offline package: synthetic tests, never real customers or paid models."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sys

import pytest
from PIL import Image

from app import native_human_reviews, storage
from app.schemas import PosterSpec
from scripts import prepare_m6_review, real_sku_batch
from scripts.prepare_m6_effort_pairs import main as effort_main
from scripts.prepare_m6_effort_pairs import prepare_effort_pairs
from scripts.prepare_m6_review import PreparationError, prepare_package
from scripts.summarize_m6_effort_pairs import main as effort_summary_main
from scripts.summarize_m6_effort_pairs import summarize_effort_pairs
from scripts.validate_m6_cohort import M6ValidationError


def _fixture(tmp_path, monkeypatch):
    monkeypatch.setenv("POSTER_DATA_DIR", str(tmp_path / "poster_store"))
    monkeypatch.setenv("POSTER_EXECUTION_DB", str(tmp_path / "ledger.sqlite3"))
    monkeypatch.setenv("POSTER_CHECKPOINT_DB", str(tmp_path / "checkpoints.sqlite3"))
    source = tmp_path / "source"
    source.mkdir()
    image = Image.new("RGB", (160, 170), (60, 80, 120))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    (source / "product.png").write_bytes(buffer.getvalue())
    manifest = source / "real_skus.csv"
    with manifest.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["sku_id", "product_image", "title", "price"],
        )
        writer.writeheader()
        writer.writerow(
            {
                "sku_id": "sku-test",
                "product_image": "product.png",
                "title": "测试商品",
                "price": "199",
            }
        )
    batch_dir = tmp_path / "batch"
    real_sku_batch.run_batch(manifest, batch_dir, apply=True)
    return batch_dir / "batch_import_results.json"


def _csv_rows(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_plan_does_not_render_or_create_any_output(tmp_path, monkeypatch):
    journal = _fixture(tmp_path, monkeypatch)
    output = tmp_path / "m6"
    plan = prepare_package(journal, output)
    assert plan["mode"] == "check"
    assert plan["batch_sku_count"] == 1
    assert plan["expected_review_rows"] == 2
    assert plan["cohort_id"].startswith("m6-")
    assert plan["human_review_performed"] is False
    assert plan["paid_model_calls"] == 0
    assert plan["review_version_policy"] == "BATCH_PINNED"
    assert not output.exists()


def test_apply_exports_both_formats_as_unverified(tmp_path, monkeypatch):
    journal = _fixture(tmp_path, monkeypatch)
    output = tmp_path / "m6"

    def unexpected_ai(*args, **kwargs):
        raise AssertionError("M6 export must not call a paid background model")

    monkeypatch.setattr("app.main.generate_ai_background", unexpected_ai)
    report = prepare_package(journal, output, apply=True)
    registry = _csv_rows(output / "m6_cohort_registry.csv")
    reviews = _csv_rows(output / "m6_output_reviews.csv")
    assert report["review_rows_created"] == 2
    assert report["cohort_id"].startswith("m6-")
    assert registry[0]["cohort_id"] == report["cohort_id"]
    assert {row["cohort_id"] for row in reviews} == {report["cohort_id"]}
    assert report["missing_output_count"] == 0
    assert registry[0]["source_asset_authorization_status"] == "UNVERIFIED"
    assert registry[0]["distinct_sku_verified"] == "UNVERIFIED"
    assert registry[0]["authorization_evidence_ref"] == ""
    assert {row["variant_id"] for row in reviews} == {
        "square",
        "feed_4x5_native",
    }
    assert all(row["overall_accept"] == "UNVERIFIED" for row in reviews)
    assert all(row["reviewer_alias"] == "" for row in reviews)
    assert all(row["reviewed_at_utc"] == "" for row in reviews)
    assert all(row["overall_reason"] == "NOT_REVIEWED" for row in reviews)
    for row in reviews:
        img = output / row["output_image_path"]
        with Image.open(img) as opened:
            assert opened.format == "PNG"
            assert opened.size == ((1024, 1024) if row["variant_id"] == "square" else (1080, 1350))
    poster_id = reviews[0]["poster_id"]
    assert storage.view(poster_id)["version"] == 1

    # The M6-reviewed image must match the digest consumed by M5j.
    native_row = next(row for row in reviews if row["variant_id"] == "feed_4x5_native")
    native_context = native_human_reviews.context(poster_id, 1, "test-reviewer")
    assert native_row["output_image_sha256"] == native_context["image_sha256"]
    assert native_row["source_square_image_sha256"] == native_context["source_image_sha256"]
    assert native_row["spec_sha256"] == native_context["spec_sha256"]
    assert report["paid_model_calls"] == 0
    assert report["ocr_inference_performed"] is False


def test_native_failure_still_keeps_expected_row(tmp_path, monkeypatch):
    journal = _fixture(tmp_path, monkeypatch)

    def bad_render(*args, **kwargs):
        raise ValueError("synthetic native overflow")

    monkeypatch.setattr("app.channel_export_routes.render_native_feed", bad_render)
    output = tmp_path / "m6"
    report = prepare_package(journal, output, apply=True)
    reviews = _csv_rows(output / "m6_output_reviews.csv")
    assert len(reviews) == 2
    assert report["missing_output_count"] == 1
    square = next(row for row in reviews if row["variant_id"] == "square")
    native = next(row for row in reviews if row["variant_id"] == "feed_4x5_native")
    assert square["output_image_path"]
    assert native["output_image_path"] == ""
    assert native["output_image_sha256"] == ""
    assert native["overall_accept"] == "UNVERIFIED"
    assert native["overall_reason"] == "EXPORT_FAILED:HTTP_422"


def test_apply_never_overwrites_existing_work(tmp_path, monkeypatch):
    journal = _fixture(tmp_path, monkeypatch)
    output = tmp_path / "m6"
    output.mkdir()
    (output / "m6_output_reviews.csv").write_text("human data", encoding="utf-8")
    with pytest.raises(PreparationError, match="已存在"):
        prepare_package(journal, output, apply=True)
    assert (output / "m6_output_reviews.csv").read_text() == "human data"


def test_refuses_incomplete_batch(tmp_path, monkeypatch):
    journal = _fixture(tmp_path, monkeypatch)
    value = json.loads(journal.read_text(encoding="utf-8"))
    value["completed"] = False
    journal.write_text(json.dumps(value), encoding="utf-8")
    output = tmp_path / "m6"
    with pytest.raises(ValueError, match="尚未完成"):
        prepare_package(journal, output, apply=True)
    assert not output.exists()


def test_offline_review_prepares_while_local_workbench_is_running(tmp_path, monkeypatch):
    """An existing web worker must not block read-only offline M6 exports."""
    from fastapi.testclient import TestClient

    from app.main import app

    journal = _fixture(tmp_path, monkeypatch)
    output = tmp_path / "m6-while-web-running"

    # The live app now owns the execution, checkpoint, and poster locks.
    # Starting another TestClient(app) inside prepare_package would fail.
    with TestClient(app) as live:
        assert live.get("/health").status_code == 200
        result = prepare_package(journal, output, apply=True)
        assert live.get("/health").status_code == 200

    assert result["missing_output_count"] == 0
    assert result["review_rows_created"] == 2
    reviews = _csv_rows(output / "m6_output_reviews.csv")
    assert {row["variant_id"] for row in reviews} == {
        "square",
        "feed_4x5_native",
    }
    for row in reviews:
        with Image.open(output / row["output_image_path"]) as image:
            assert image.format == "PNG"
    assert result["human_review_performed"] is False
    assert result["ocr_inference_performed"] is False
    assert result["paid_model_calls"] == 0


def _publish_later_version(poster_id: str):
    """Simulate a user editing a poster after the M5g batch was completed."""
    current = storage.version_view(poster_id, 1)
    spec = PosterSpec.model_validate(
        {
            **current["spec"],
            "title": "后续修改版本",
        }
    )
    buffer = io.BytesIO()
    Image.new("RGB", (1024, 1024), (210, 30, 40)).save(buffer, "PNG")
    return storage.new_version(poster_id, spec, buffer.getvalue())


def test_m6_review_package_uses_exact_batch_pinned_version_after_later_edit(
    tmp_path,
    monkeypatch,
):
    journal = _fixture(tmp_path, monkeypatch)
    batch = json.loads(journal.read_text(encoding="utf-8"))
    record = batch["rows"]["sku-test"]
    poster_id = record["poster_id"]
    assert record["version"] == 1
    original_square = storage.version_path(poster_id, 1).read_bytes()

    later = _publish_later_version(poster_id)
    assert later["version"] == 2
    assert later["spec"]["title"] == "后续修改版本"

    output = tmp_path / "m6-pinned-version"
    report = prepare_package(journal, output, apply=True)
    reviews = _csv_rows(output / "m6_output_reviews.csv")
    square = next(row for row in reviews if row["variant_id"] == "square")
    native = next(row for row in reviews if row["variant_id"] == "feed_4x5_native")

    assert report["missing_output_count"] == 0
    assert {row["source_version"] for row in reviews} == {"1"}
    assert square["output_image_sha256"] == hashlib.sha256(original_square).hexdigest()
    context = native_human_reviews.context(poster_id, 1, "test-reviewer")
    assert native["source_square_image_sha256"] == context["source_image_sha256"]
    assert native["spec_sha256"] == context["spec_sha256"]
    with Image.open(output / native["output_image_path"]) as image:
        assert image.size == (1080, 1350)


def test_m6_review_package_does_not_fallback_to_latest_when_pinned_version_is_missing(
    tmp_path,
    monkeypatch,
):
    journal = _fixture(tmp_path, monkeypatch)
    batch = json.loads(journal.read_text(encoding="utf-8"))
    poster_id = batch["rows"]["sku-test"]["poster_id"]
    _publish_later_version(poster_id)
    storage.poster_dir(poster_id).joinpath("versions", "v1.png").unlink()

    output = tmp_path / "m6-missing-pinned-version"
    report = prepare_package(journal, output, apply=True)
    reviews = _csv_rows(output / "m6_output_reviews.csv")

    assert report["missing_output_count"] == 2
    assert len(reviews) == 2
    assert all(row["source_version"] == "1" for row in reviews)
    assert all(row["output_image_path"] == "" for row in reviews)
    assert all(row["overall_reason"].startswith("OUTPUT_MISSING:SOURCE_INVALID") for row in reviews)


def test_review_latest_preserves_first_pass_and_exports_current_version(tmp_path, monkeypatch):
    journal = _fixture(tmp_path, monkeypatch)
    journal_bytes = journal.read_bytes()
    poster_id = json.loads(journal_bytes)["rows"]["sku-test"]["poster_id"]
    first = tmp_path / "first-pass"
    initial = prepare_package(journal, first, apply=True)
    initial_files = {p.relative_to(first): p.read_bytes() for p in first.rglob("*") if p.is_file()}
    _publish_later_version(poster_id)
    final = tmp_path / "corrected"
    plan = prepare_package(journal, final, review_latest=True)
    assert plan["review_version_policy"] == "LATEST_PUBLISHED_PER_SKU"
    assert not final.exists()
    report = prepare_package(journal, final, apply=True, review_latest=True)
    reviews = _csv_rows(final / "m6_output_reviews.csv")
    square, native = reviews
    assert report["review_version_policy"] == "LATEST_PUBLISHED_PER_SKU"
    assert report["cohort_id"] == initial["cohort_id"]
    assert report["source_batch_journal_sha256"] == initial["source_batch_journal_sha256"]
    assert report["missing_output_count"] == 0
    assert {row["source_version"] for row in reviews} == {"2"}
    assert all(row["overall_accept"] == "UNVERIFIED" for row in reviews)
    expected_square_sha = hashlib.sha256(
        storage.version_path(poster_id, 2).read_bytes()
    ).hexdigest()
    assert square["output_image_sha256"] == expected_square_sha
    context = native_human_reviews.context(poster_id, 2, "test-reviewer")
    assert native["source_square_image_sha256"] == context["source_image_sha256"]
    assert native["spec_sha256"] == context["spec_sha256"]
    assert journal.read_bytes() == journal_bytes
    final_first_files = {
        p.relative_to(first): p.read_bytes() for p in first.rglob("*") if p.is_file()
    }
    assert initial_files == final_first_files
    assert storage.view(poster_id)["version"] == 2


@pytest.mark.parametrize("version", [1, 2])
def test_review_latest_does_not_fallback_when_required_version_is_missing(
    tmp_path, monkeypatch, version
):
    journal = _fixture(tmp_path, monkeypatch)
    poster_id = json.loads(journal.read_bytes())["rows"]["sku-test"]["poster_id"]
    _publish_later_version(poster_id)
    storage.version_path(poster_id, version).unlink()
    output = tmp_path / "missing-version"
    result = prepare_package(journal, output, apply=True, review_latest=True)
    reviews = _csv_rows(output / "m6_output_reviews.csv")
    assert result["missing_output_count"] == 2
    assert len(reviews) == 2
    assert all(row["overall_accept"] == "UNVERIFIED" for row in reviews)
    assert all(not row["output_image_path"] for row in reviews)
    assert not list((output / "images").glob("*.png"))


def test_review_latest_rejects_version_change_during_export(tmp_path, monkeypatch):
    journal = _fixture(tmp_path, monkeypatch)
    poster_id = json.loads(journal.read_bytes())["rows"]["sku-test"]["poster_id"]
    _publish_later_version(poster_id)
    original_download = prepare_m6_review.download_channel_export

    def edit_during_export(pid, version, variant):
        response = original_download(pid, version, variant)
        assert version == 2
        _publish_later_version(pid)
        return response

    monkeypatch.setattr(prepare_m6_review, "download_channel_export", edit_during_export)
    output = tmp_path / "raced-review"
    result = prepare_package(journal, output, apply=True, review_latest=True)
    reviews = _csv_rows(output / "m6_output_reviews.csv")
    assert storage.view(poster_id)["version"] == 3
    assert result["missing_output_count"] == 2
    assert len(reviews) == 2
    assert all(row["overall_reason"] == "OUTPUT_MISSING:SOURCE_CHANGED" for row in reviews)
    assert not list((output / "images").glob("*.png"))


def test_review_latest_rejects_invalid_published_spec(tmp_path, monkeypatch):
    journal = _fixture(tmp_path, monkeypatch)
    poster_id = json.loads(journal.read_bytes())["rows"]["sku-test"]["poster_id"]
    _publish_later_version(poster_id)
    (storage.poster_dir(poster_id) / "versions" / "v2.json").write_text("[]", encoding="utf-8")
    output = tmp_path / "invalid-spec"
    result = prepare_package(journal, output, apply=True, review_latest=True)
    rows = _csv_rows(output / "m6_output_reviews.csv")
    assert result["missing_output_count"] == 2
    assert len(rows) == 2
    assert all(not row["output_image_path"] for row in rows)
    assert all(row["overall_reason"].startswith("OUTPUT_MISSING:SOURCE_INVALID") for row in rows)


@pytest.mark.parametrize("artifact", ["product", "render", "spec"])
def test_m6_review_package_rejects_receipt_mismatch(
    tmp_path,
    monkeypatch,
    artifact,
):
    """Valid-looking local edits must not replace the M5g creation evidence."""
    journal = _fixture(tmp_path, monkeypatch)
    batch = json.loads(journal.read_text(encoding="utf-8"))
    poster_id = batch["rows"]["sku-test"]["poster_id"]
    poster_dir = storage.poster_dir(poster_id)

    if artifact == "product":
        target = poster_dir / "assets" / "product.png"
        with Image.open(target) as image:
            size = image.size
        Image.new("RGB", size, (220, 20, 30)).save(target, format="PNG")
    elif artifact == "render":
        target = poster_dir / "versions" / "v1.png"
        Image.new("RGB", (1024, 1024), (220, 20, 30)).save(target, format="PNG")
    else:
        target = poster_dir / "versions" / "v1.json"
        spec = json.loads(target.read_text(encoding="utf-8"))
        spec["title"] = "被手工篡改的规格"
        target.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

    output = tmp_path / f"m6-tampered-{artifact}"
    report = prepare_package(journal, output, apply=True)
    reviews = _csv_rows(output / "m6_output_reviews.csv")

    assert report["missing_output_count"] == 2
    assert len(reviews) == 2
    assert all(row["output_image_path"] == "" for row in reviews)
    assert all(row["output_image_sha256"] == "" for row in reviews)
    assert all(row["overall_reason"].startswith("OUTPUT_MISSING:SOURCE_INVALID") for row in reviews)


def _packages(tmp_path, monkeypatch, *, edit=True):
    journal = _fixture(tmp_path, monkeypatch)
    first = tmp_path / "first"
    final = tmp_path / "final"
    prepare_package(journal, first, apply=True)
    poster_id = json.loads(journal.read_bytes())["rows"]["sku-test"]["poster_id"]
    if edit:
        _publish_later_version(poster_id)
    prepare_package(journal, final, apply=True, review_latest=True)
    return journal, first / "m6_output_reviews.csv", final / "m6_output_reviews.csv", poster_id


def test_pair_binds_exact_snapshots_without_claiming_measurement(tmp_path, monkeypatch):
    journal, first, final, _ = _packages(tmp_path, monkeypatch)
    report, rows = prepare_effort_pairs(journal, first, final)
    assert report["status"] == "UNMEASURED_WORKSHEET"
    assert report["expected_output_count"] == report["paired_output_count"] == 2
    assert report["first_pass_quality_measured"] is False
    assert report["human_correction_effort_measured"] is False
    assert report["paid_model_calls"] == 0
    assert {row["variant_id"] for row in rows} == {"square", "feed_4x5_native"}
    first_rows = list(csv.DictReader(first.read_text(encoding="utf-8").splitlines()))
    final_rows = list(csv.DictReader(final.read_text(encoding="utf-8").splitlines()))
    for row, a, b in zip(rows, first_rows, final_rows, strict=True):
        assert row["first_source_version"] == "1"
        assert row["final_source_version"] == "2"
        assert row["first_output_image_sha256"] == a["output_image_sha256"]
        assert row["final_output_image_sha256"] == b["output_image_sha256"]
        assert row["first_spec_sha256"] == a["spec_sha256"]
        assert row["final_spec_sha256"] == b["spec_sha256"]
        for field in (
            "first_pass_decision",
            "final_decision",
            "review_active_seconds",
            "correction_active_seconds",
            "correction_count",
            "reviewer_alias",
            "evidence_ref",
        ):
            assert row[field] == ""


def test_pair_rejects_removed_or_duplicate_row(tmp_path, monkeypatch):
    journal, first, final, _ = _packages(tmp_path, monkeypatch)
    original = first.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    for payload in ("".join(lines[:-1]), original + lines[-1]):
        first.write_text(payload, encoding="utf-8")
        with pytest.raises(M6ValidationError):
            prepare_effort_pairs(journal, first, final)


def test_pair_rejects_tampered_native_png_even_if_csv_hash_changed(tmp_path, monkeypatch):
    journal, first, final, _ = _packages(tmp_path, monkeypatch)
    rows = list(csv.DictReader(final.read_text(encoding="utf-8").splitlines()))
    native = rows[1]
    # v1 is a valid native PNG at the correct resolution, but not the v2 output.
    old_native = first.parent / native["output_image_path"]
    new_native = final.parent / native["output_image_path"]
    new_native.write_bytes(old_native.read_bytes())
    native["output_image_sha256"] = hashlib.sha256(new_native.read_bytes()).hexdigest()
    with final.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(M6ValidationError, match="native"):
        prepare_effort_pairs(journal, first, final)


def test_pair_rejects_stale_final_and_damaged_v1(tmp_path, monkeypatch):
    journal, first, final, poster_id = _packages(tmp_path, monkeypatch)
    _publish_later_version(poster_id)
    with pytest.raises(M6ValidationError):
        prepare_effort_pairs(journal, first, final)
    storage.version_path(poster_id, 1).unlink()
    with pytest.raises((M6ValidationError, ValueError)):
        prepare_effort_pairs(journal, first, final)


def test_effort_pair_cli_writes_complete_private_csv_once(tmp_path, monkeypatch):
    journal, first, final, _ = _packages(tmp_path, monkeypatch)
    output = tmp_path / "private-effort.csv"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prepare_m6_effort_pairs",
            "--journal",
            str(journal),
            "--first-reviews",
            str(first),
            "--final-reviews",
            str(final),
            "--output",
            str(output),
        ],
    )
    assert effort_main() == 0
    raw = output.read_bytes()
    rows = _csv_rows(output)
    assert len(rows) == 2
    assert all(not row["correction_active_seconds"] for row in rows)
    with pytest.raises(SystemExit) as exc:
        effort_main()
    assert exc.value.code == 2
    assert output.read_bytes() == raw


def _write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _effort_fixture(tmp_path, monkeypatch, *, edit=True):
    journal, first, final, _ = _packages(tmp_path, monkeypatch, edit=edit)
    for path in (first, final):
        rows = _csv_rows(path)
        for row in rows:
            row.update(
                overall_accept="PASS",
                reviewer_alias="synthetic-reviewer",
                reviewed_at_utc="2026-12-07T00:00:00Z",
            )
        _write_rows(path, rows)
    _, rows = prepare_effort_pairs(journal, first, final)
    path = tmp_path / "measurements.csv"
    return journal, first, final, path, rows


def _record_effort(row, seconds, count):
    row.update(
        first_pass_decision="PASS",
        final_decision="PASS",
        review_active_seconds="12.5",
        correction_active_seconds=str(seconds),
        correction_count=str(count),
        reviewer_alias="synthetic-reviewer",
        evidence_ref="synthetic-label-fixture",
    )


def test_effort_summary_preserves_denominator_and_discloses_missing(tmp_path, monkeypatch):
    journal, first, final, log, rows = _effort_fixture(tmp_path, monkeypatch)
    _write_rows(log, rows)
    empty = summarize_effort_pairs(journal, first, final, log)
    assert empty["first_pass"]["recorded_count"] == 0
    assert empty["first_pass"]["reported_pass_fraction"] is None
    assert empty["correction_effort"]["reported_total_active_seconds"] is None
    _record_effort(rows[0], 25, 2)
    _write_rows(log, rows)
    partial = summarize_effort_pairs(journal, first, final, log)
    assert partial["expected_output_count"] == 2
    assert partial["first_pass"]["coverage_fraction"] == 0.5
    assert partial["first_pass"]["reported_pass_fraction"] is None
    assert partial["correction_effort"]["reported_total_active_seconds"] == 25
    assert partial["correction_effort"]["missing_count"] == 1
    first_rows = _csv_rows(first)
    first_rows[0]["overall_accept"] = "FAIL"
    _write_rows(first, first_rows)
    rows[0]["first_pass_decision"] = "FAIL"
    _record_effort(rows[1], 15, 1)
    _write_rows(log, rows)
    full = summarize_effort_pairs(journal, first, final, log)
    assert full["first_pass"]["reported_pass_fraction"] == 0.5
    assert full["correction_effort"]["reported_total_active_seconds"] == 40
    assert full["correction_effort"]["reported_median_active_seconds"] == 20
    assert full["correction_effort"]["reported_median_correction_count_per_output"] == 1.5
    assert full["status"] == "OPERATOR_MEASUREMENTS_ONLY_NOT_ATTESTED"
    assert full["timing_attested"] is False
    assert full["quality_verified"] is False
    assert full["approved_for_publication"] is False
    assert "synthetic-reviewer" not in json.dumps(full)
    assert "sku-test" not in json.dumps(full)
    _write_rows(log, rows[1:])
    with pytest.raises(M6ValidationError):
        summarize_effort_pairs(journal, first, final, log)


def test_effort_summary_distinguishes_explicit_zero_from_blank(tmp_path, monkeypatch):
    journal, first, final, log, rows = _effort_fixture(tmp_path, monkeypatch, edit=False)
    _record_effort(rows[0], 0, 0)
    _record_effort(rows[1], 0, 0)
    rows[1]["correction_active_seconds"] = ""
    _write_rows(log, rows)
    report = summarize_effort_pairs(journal, first, final, log)
    assert report["correction_effort"]["recorded_count"] == 1
    assert report["correction_effort"]["reported_total_active_seconds"] == 0
    assert report["correction_effort"]["reported_median_active_seconds"] == 0
    assert report["correction_effort"]["reported_zero_correction_outputs"] == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("first_spec_sha256", "a" * 64),
        ("first_pass_decision", "FAIL"),
        ("reviewer_alias", "other-reviewer"),
        ("review_active_seconds", "NaN"),
        ("correction_active_seconds", "-1"),
        ("correction_count", "1.5"),
        ("correction_count", "0"),
    ],
)
def test_effort_summary_rejects_wrong_identity_decision_or_number(
    tmp_path, monkeypatch, field, value
):
    journal, first, final, log, rows = _effort_fixture(tmp_path, monkeypatch)
    _record_effort(rows[0], 25, 2)
    rows[0][field] = value
    _write_rows(log, rows)
    with pytest.raises(M6ValidationError):
        summarize_effort_pairs(journal, first, final, log)


def test_effort_summary_rejects_zero_for_changed_output(tmp_path, monkeypatch):
    journal, first, final, log, rows = _effort_fixture(tmp_path, monkeypatch)
    _record_effort(rows[0], 0, 0)
    _write_rows(log, rows)
    with pytest.raises(M6ValidationError, match="零修正"):
        summarize_effort_pairs(journal, first, final, log)


def test_effort_summary_cli_only_publishes_new_output(tmp_path, monkeypatch):
    journal, first, final, log, rows = _effort_fixture(tmp_path, monkeypatch)
    _write_rows(log, rows)
    destination = tmp_path / "summary.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "summarize_m6_effort_pairs",
            "--journal",
            str(journal),
            "--first-reviews",
            str(first),
            "--final-reviews",
            str(final),
            "--measurements",
            str(log),
            "--output",
            str(destination),
        ],
    )
    assert effort_summary_main() == 0
    original = destination.read_bytes()
    assert json.loads(original)["first_pass"]["reported_pass_fraction"] is None
    with pytest.raises(SystemExit) as exc:
        effort_summary_main()
    assert exc.value.code == 2
    assert destination.read_bytes() == original


def test_review_preparation_rejects_journal_change_after_scope_snapshot(tmp_path, monkeypatch):
    journal = _fixture(tmp_path, monkeypatch)
    original_load_scope = prepare_m6_review.load_batch_scope

    def mutate_after_scope(path):
        scope = original_load_scope(path)
        path.write_bytes(path.read_bytes() + b"\n")
        return scope

    monkeypatch.setattr(prepare_m6_review, "load_batch_scope", mutate_after_scope)
    with pytest.raises(PreparationError, match="账本在读取过程中变化"):
        prepare_package(journal, tmp_path / "review")
