"""Durable, opt-in DesignDocument OCR execution journal (never release authority)."""

import hashlib
import json
import os
import sqlite3
import uuid
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import app.designs.ocr_runs as ocr_runs
import app.designs.rasterization as rasterization
import app.designs.visual_runs as visual_runs
from app.designs.ocr_model_policy import model_directory_sha256
from app.main import app
from app.ocr_provider import OCRLines, OCRUnavailable

APPROVER = "ocr-approver-" + "A" * 48
EXPORTER = "ocr-exporter-" + "B" * 48


@pytest.fixture
def ocr_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("POSTER_DATA_DIR", str(tmp_path / "posters"))
    monkeypatch.setenv("POSTER_EXECUTION_DB", str(tmp_path / "executions.sqlite3"))
    monkeypatch.setenv("POSTER_CHECKPOINT_DB", str(tmp_path / "checkpoints.sqlite3"))
    monkeypatch.setenv("POSTER_DESIGN_DB", str(tmp_path / "designs.sqlite3"))
    monkeypatch.setenv("POSTER_DESIGN_ASSET_DIR", str(tmp_path / "design-assets"))
    monkeypatch.setenv("POSTER_DESIGN_OCR_RUNS_ENABLED", "1")
    detector = tmp_path / "local-detector"
    recognizer = tmp_path / "local-recognizer"
    for root in (detector, recognizer):
        root.mkdir()
        (root / "inference.json").write_text('{"fake":"model"}', encoding="utf-8")
        (root / "weights.bin").write_bytes(b"synthetic-not-real-ocr-model")
    monkeypatch.setenv(
        "POSTER_DESIGN_OCR_MODEL_CONFIG_JSON",
        json.dumps(
            {
                "schema_version": 1,
                "text_detection_model_dir": str(detector),
                "text_recognition_model_dir": str(recognizer),
                "text_detection_sha256": model_directory_sha256(detector),
                "text_recognition_sha256": model_directory_sha256(recognizer),
            }
        ),
    )
    monkeypatch.setenv(
        "POSTER_DESIGN_REVIEWERS_JSON",
        json.dumps(
            {
                "approver": {
                    "token_sha256": hashlib.sha256(APPROVER.encode()).hexdigest(),
                    "scopes": ["approve"],
                },
                "exporter": {
                    "token_sha256": hashlib.sha256(EXPORTER.encode()).hexdigest(),
                    "scopes": ["export"],
                },
            }
        ),
    )
    raster_bytes = BytesIO()
    Image.new("RGB", (1024, 1024), (12, 23, 34)).save(raster_bytes, format="PNG")
    monkeypatch.setattr(
        rasterization,
        "_convert_svg_to_png",
        lambda svg, width, height: (raster_bytes.getvalue(), "test-raster/1"),
    )
    return tmp_path / "designs.sqlite3"


def _headers(token=EXPORTER):
    return {"Authorization": "Bearer " + token}


def _prepare(client, product_bytes, *, cta="立即抢购"):
    data = {"title": "双十一牙刷", "price": "199.90"}
    if cta is not None:
        data["cta"] = cta
    created = client.post(
        "/api/designs",
        data=data,
        files={"product": ("product.png", product_bytes, "image/png")},
    )
    assert created.status_code == 201, created.text
    doc = created.json()["document"]["document_id"]
    target = client.get(f"/api/designs/{doc}/approval-target").json()
    approved = client.post(
        f"/api/designs/{doc}/approvals",
        json={
            "approval_id": "approval-" + uuid.uuid4().hex,
            "expected_revision": target["revision"],
            "spec_digest": target["spec_digest"],
            "asset_manifest_digest": target["asset_manifest_digest"],
        },
        headers=_headers(APPROVER),
    )
    assert approved.status_code == 201, approved.text
    raster = client.get(f"/api/designs/{doc}/revisions/1/approved.png", headers=_headers())
    assert raster.status_code == 200, raster.text
    return doc, {
        "operation_id": "ocr_" + uuid.uuid4().hex,
        "svg_sha256": raster.headers["x-approved-svg-sha256"],
        "png_sha256": raster.headers["x-raster-png-sha256"],
    }


def _url(doc):
    return f"/api/designs/{doc}/revisions/1/ocr-runs"


def _ocr_lines():
    return OCRLines(
        [
            {"text": "双十一牙刷", "score": 0.99, "bbox": [2, 4, 210, 55]},
            {"text": "¥199.90", "score": 0.98, "bbox": [2, 65, 210, 115]},
            {"text": "立即抢购", "score": 0.97, "bbox": [2, 125, 210, 170]},
        ],
        {
            "source": "paddleocr_adapter",
            "line_count": 3,
            "attested": True,
            "inference_started_at": "2026-11-23T03:00:00+00:00",
            "inference_finished_at": "2026-11-23T03:00:00.125000+00:00",
            "inference_elapsed_ms": 125.0,
        },
    )


def test_explicit_ocr_run_is_journaled_idempotent_and_survives_restart(
    ocr_paths, product_bytes, monkeypatch
):
    seen = []

    def fake_recognize(path, **kwargs):
        seen.append(path.read_bytes())
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", fake_recognize)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        response = client.post(_url(doc), json=payload, headers=_headers())
        assert response.status_code == 201, response.text
        data = response.json()
        assert data["status"] == "EXECUTED"
        assert data["png_sha256"] == payload["png_sha256"]
        assert data["svg_sha256"] == payload["svg_sha256"]
        assert data["approval_id"].startswith("approval-")
        assert data["principal_id"] == "exporter"
        assert len(data["model_profile_sha256"]) == 64
        assert len(data["observations"]) == 3
        assert data["runtime_attested"] is False
        assert data["quality_verified"] is False
        assert data["release_ready"] is False
        assert data["runtime"]["attested"] is False
        assert data["runtime"]["inference_started_at"] == "2026-11-23T03:00:00+00:00"
        assert data["runtime"]["inference_finished_at"] == "2026-11-23T03:00:00.125000+00:00"
        assert data["runtime"]["inference_elapsed_ms"] == 125.0
        assert data["replayed"] is False
        assert len(seen) == 1
        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200, replay.text
        assert replay.json()["replayed"] is True
        assert len(seen) == 1
        changed = client.post(
            _url(doc), json={**payload, "png_sha256": "0" * 64}, headers=_headers()
        )
        assert changed.status_code == 409
        assert changed.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        assert len(seen) == 1

    with TestClient(app) as restarted:
        lookup = restarted.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert lookup.status_code == 200, lookup.text
        assert lookup.json()["status"] == "EXECUTED"
        assert lookup.json()["runtime_attested"] is False
        replay = restarted.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200
        assert replay.json()["replayed"] is True
        assert len(seen) == 1


def test_disabled_or_missing_export_identity_never_invokes_model(
    ocr_paths, product_bytes, monkeypatch
):
    invoked = []

    def model(path, **kwargs):
        invoked.append(1)
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", model)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        assert client.post(_url(doc), json=payload).status_code == 401
        assert client.post(_url(doc), json=payload, headers=_headers(APPROVER)).status_code == 403
        assert invoked == []

    monkeypatch.setenv("POSTER_DESIGN_OCR_RUNS_ENABLED", "0")
    with TestClient(app) as disabled:
        blocked = disabled.post(_url(doc), json=payload, headers=_headers())
        assert blocked.status_code == 403
        assert blocked.json()["error"]["code"] == "OCR_EXECUTION_DISABLED"
        assert invoked == []


def test_change_during_ocr_preserves_unknown_without_retry(ocr_paths, product_bytes, monkeypatch):
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        seen = []

        def racing_recognize(path, **kwargs):
            seen.append(1)
            changed = client.post(
                f"/api/designs/{doc}/commands",
                json={
                    "command_id": "ocr-inference-race-0001",
                    "expected_revision": 1,
                    "actor": "user",
                    "operations": [{"op": "set_text", "node_id": "title", "text": "变更后标题"}],
                },
            )
            assert changed.status_code == 200, changed.text
            return _ocr_lines()

        monkeypatch.setattr(ocr_runs, "recognize", racing_recognize)
        first = client.post(_url(doc), json=payload, headers=_headers())
        assert first.status_code == 201, first.text
        assert first.json()["status"] == "UNKNOWN"
        assert first.json()["reason"] == "SOURCE_CHANGED"
        assert first.json()["observations"] == []
        assert first.json()["release_ready"] is False
        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200
        assert replay.json()["status"] == "UNKNOWN"
        assert len(seen) == 1


def test_abandoned_executing_is_unknown_after_restart(ocr_paths, product_bytes, monkeypatch):
    monkeypatch.setattr(ocr_runs, "recognize", lambda path, **kwargs: _ocr_lines())
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        assert client.post(_url(doc), json=payload, headers=_headers()).status_code == 201

    # Simulate a process termination after durable admission, before the
    # terminal receipt. The next lifespan must NOT silently rerun OCR.
    with sqlite3.connect(ocr_paths) as connection:
        connection.execute(
            "UPDATE design_ocr_runs SET status='EXECUTING', finished_at=NULL WHERE operation_id=?",
            (payload["operation_id"],),
        )
    model_calls = []
    monkeypatch.setattr(ocr_runs, "recognize", lambda path, **kwargs: model_calls.append(1))
    with TestClient(app) as restarted:
        lookup = restarted.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert lookup.status_code == 200
        assert lookup.json()["status"] == "UNKNOWN"
        assert lookup.json()["reason"] == "RECOVERED_AFTER_RESTART"
        replay = restarted.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200
        assert replay.json()["status"] == "UNKNOWN"
        assert model_calls == []


def test_missing_target_or_missing_engine_never_fabricates_execution(
    ocr_paths, product_bytes, monkeypatch
):
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes, cta=None)
        no_cta = client.post(_url(doc), json=payload, headers=_headers())
        assert no_cta.status_code == 409
        assert no_cta.json()["error"]["code"] == "OCR_TARGET_INCOMPLETE"

        complete_doc, valid_payload = _prepare(client, product_bytes)

        def unavailable(path, **kwargs):
            raise OCRUnavailable("model unavailable")

        monkeypatch.setattr(ocr_runs, "recognize", unavailable)
        response = client.post(_url(complete_doc), json=valid_payload, headers=_headers())
        assert response.status_code == 201
        assert response.json()["status"] == "UNAVAILABLE"
        assert response.json()["runtime_attested"] is False
        assert response.json()["observations"] == []


def test_invalid_model_result_is_unknown_not_verified(ocr_paths, product_bytes, monkeypatch):
    monkeypatch.setattr(
        ocr_runs,
        "recognize",
        lambda path, **kwargs: OCRLines(
            [{"text": "spoofed", "score": None, "bbox": [0, 0, 20, 20]}],
            {"attested": True},
        ),
    )
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        response = client.post(_url(doc), json=payload, headers=_headers())
        assert response.status_code == 201
        assert response.json()["status"] == "UNKNOWN"
        assert response.json()["observations"] == []
        assert response.json()["release_ready"] is False


def test_missing_model_profile_rejects_before_journal_admission(
    ocr_paths, product_bytes, monkeypatch
):
    # Configuration is frozen at lifespan startup, not mutable per request.
    monkeypatch.delenv("POSTER_DESIGN_OCR_MODEL_CONFIG_JSON")
    calls = []
    monkeypatch.setattr(ocr_runs, "recognize", lambda path, **kwargs: calls.append(1))
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        rejected = client.post(_url(doc), json=payload, headers=_headers())
        assert rejected.status_code == 503
        assert rejected.json()["error"]["code"] == "OCR_LOCAL_MODEL_PROFILE_UNAVAILABLE"
        assert calls == []
    with sqlite3.connect(ocr_paths) as conn:
        assert conn.execute("SELECT COUNT(*) FROM design_ocr_runs").fetchone()[0] == 0


def test_changed_local_model_is_not_used_or_journaled(ocr_paths, product_bytes, monkeypatch):
    calls = []
    monkeypatch.setattr(ocr_runs, "recognize", lambda path, **kwargs: calls.append(1))
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        (ocr_paths.parent / "local-detector" / "weights.bin").write_bytes(b"tampered!")
        rejected = client.post(_url(doc), json=payload, headers=_headers())
        assert rejected.status_code == 503
        assert rejected.json()["error"]["code"] == "OCR_LOCAL_MODEL_PROFILE_UNAVAILABLE"
        assert calls == []
    with sqlite3.connect(ocr_paths) as conn:
        assert conn.execute("SELECT COUNT(*) FROM design_ocr_runs").fetchone()[0] == 0


def test_model_mutation_during_inference_remains_unknown(ocr_paths, product_bytes, monkeypatch):
    received_model_dirs = []

    def mutate_model_after_admission(path, **kwargs):
        received_model_dirs.append(kwargs["model_dirs"])
        (ocr_paths.parent / "local-recognizer" / "weights.bin").write_bytes(b"mutated-in-flight")
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", mutate_model_after_admission)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        result = client.post(_url(doc), json=payload, headers=_headers())
        assert result.status_code == 201, result.text
        assert result.json()["status"] == "UNKNOWN"
        assert result.json()["reason"] == "MODEL_PROFILE_CHANGED"
        assert result.json()["observations"] == []
        assert result.json()["release_ready"] is False
        assert len(received_model_dirs) == 1
        assert received_model_dirs[0][0].endswith("local-detector")
        assert received_model_dirs[0][1].endswith("local-recognizer")


def test_old_sqlite_journal_without_model_column_migrates_in_place(
    ocr_paths, product_bytes, monkeypatch
):
    monkeypatch.setattr(ocr_runs, "recognize", lambda path, **kwargs: _ocr_lines())
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        created = client.post(_url(doc), json=payload, headers=_headers())
        assert created.status_code == 201, created.text
        assert created.json()["status"] == "EXECUTED"

    with sqlite3.connect(ocr_paths) as conn:
        conn.execute("ALTER TABLE design_ocr_runs DROP COLUMN model_profile_sha256")
    with TestClient(app) as restarted:
        recorded = restarted.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert recorded.status_code == 200, recorded.text
        assert recorded.json()["status"] == "EXECUTED"
        assert recorded.json()["model_profile_sha256"] is None
        assert recorded.json()["release_ready"] is False


def test_journaled_ocr_comparison_revalidates_exact_run_without_reexecuting(
    ocr_paths, product_bytes, monkeypatch
):
    calls = []

    def predict(image, **kwargs):
        calls.append(image.read_bytes())
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", predict)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        initial = client.post(_url(doc), json=payload, headers=_headers())
        assert initial.status_code == 201, initial.text
        assert initial.json()["status"] == "EXECUTED"
        comparison_url = _url(doc) + "/" + payload["operation_id"] + "/comparison-preview"
        compared = client.get(comparison_url, headers=_headers())
        assert compared.status_code == 200, compared.text
        report = compared.json()
        assert report["operation_id"] == payload["operation_id"]
        assert report["journal_status"] == "EXECUTED"
        assert report["source_state"] == "CURRENT_EXECUTED_UNATTESTED"
        assert report["svg_sha256"] == payload["svg_sha256"]
        assert report["png_sha256"] == payload["png_sha256"]
        assert report["declared_consistency"] == "MATCHES_EXPECTED"
        assert all(item["status"] == "MATCHED" for item in report["field_checks"])
        assert report["ocr_status"] == "OBSERVATIONS_UNATTESTED"
        assert report["runtime_attested"] is False
        assert report["quality_verified"] is False
        assert report["release_ready"] is False
        assert compared.headers["cache-control"] == "no-store"
        assert len(calls) == 1
        assert client.get(comparison_url).status_code == 401
        assert client.get(comparison_url, headers=_headers(APPROVER)).status_code == 403
        repair_url = _url(doc) + "/" + payload["operation_id"] + "/repair-review"
        repair = client.get(repair_url, headers=_headers())
        assert repair.status_code == 200, repair.text
        plan = repair.json()
        assert plan["source_operation_id"] == payload["operation_id"]
        assert plan["next_action"] == "MANUAL_REVIEW"
        assert len(plan["tasks"]) == 3
        assert all(task["action"] == "REVIEW_LAYOUT" for task in plan["tasks"])
        assert plan["proposal"] is None
        assert plan["repair_authorized"] is False
        assert client.get(repair_url).status_code == 401
        assert client.get(repair_url, headers=_headers(APPROVER)).status_code == 403
        assert len(calls) == 1

    with TestClient(app) as restarted:
        read_again = restarted.get(comparison_url, headers=_headers())
        assert read_again.status_code == 200, read_again.text
        assert (
            read_again.json()["comparison_fingerprint_sha256"]
            == report["comparison_fingerprint_sha256"]
        )
        assert len(calls) == 1

        changed = restarted.post(
            f"/api/designs/{doc}/commands",
            json={
                "command_id": "cmd-journaled-ocr-change-0001",
                "expected_revision": 1,
                "actor": "user",
                "operations": [{"op": "set_text", "node_id": "title", "text": "新版标题"}],
            },
        )
        assert changed.status_code == 200, changed.text
        stale = restarted.get(comparison_url, headers=_headers())
        assert stale.status_code == 409, stale.text
        assert stale.json()["error"]["code"] == "REVISION_CONFLICT"
        assert restarted.get(repair_url, headers=_headers()).status_code == 409
        assert len(calls) == 1


def test_journaled_ocr_comparison_never_promotes_unknown_or_corrupt_source(
    ocr_paths, product_bytes, monkeypatch
):
    monkeypatch.setattr(ocr_runs, "recognize", lambda image, **kwargs: _ocr_lines())
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        assert client.post(_url(doc), json=payload, headers=_headers()).status_code == 201
        endpoint = _url(doc) + "/" + payload["operation_id"] + "/comparison-preview"

        with sqlite3.connect(ocr_paths) as connection:
            observations_json, runtime_json = connection.execute(
                "SELECT observations_json, runtime_json FROM design_ocr_runs WHERE operation_id=?",
                (payload["operation_id"],),
            ).fetchone()
            connection.execute(
                "UPDATE design_ocr_runs SET status='UNKNOWN', observations_json=NULL,"
                " runtime_json=NULL, reason='RECOVERED_AFTER_RESTART' WHERE operation_id=?",
                (payload["operation_id"],),
            )
        uncertain = client.get(endpoint, headers=_headers())
        assert uncertain.status_code == 409, uncertain.text
        assert uncertain.json()["error"]["code"] == "OCR_RUN_NOT_EXECUTED"
        assert uncertain.json()["error"]["message"]

        with sqlite3.connect(ocr_paths) as connection:
            connection.execute(
                "UPDATE design_ocr_runs SET status='EXECUTED', observations_json=?, runtime_json=?,"
                " reason=NULL, svg_sha256=? WHERE operation_id=?",
                (observations_json, runtime_json, "0" * 64, payload["operation_id"]),
            )
        wrong_source = client.get(endpoint, headers=_headers())
        assert wrong_source.status_code == 409, wrong_source.text
        assert wrong_source.json()["error"]["code"] == "OCR_SOURCE_MISMATCH"
        assert (
            client.get(
                _url(doc) + "/" + "ocr_" + "f" * 32 + "/comparison-preview",
                headers=_headers(),
            ).status_code
            == 404
        )


def test_journaled_ocr_comparison_blocks_model_and_raster_drift(
    ocr_paths, product_bytes, monkeypatch
):
    monkeypatch.setattr(ocr_runs, "recognize", lambda image, **kwargs: _ocr_lines())
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        assert client.post(_url(doc), json=payload, headers=_headers()).status_code == 201
        endpoint = _url(doc) + "/" + payload["operation_id"] + "/comparison-preview"

        weights = ocr_paths.parent / "local-detector" / "weights.bin"
        original = weights.read_bytes()
        weights.write_bytes(b"corrupted-local-model")
        changed_model = client.get(endpoint, headers=_headers())
        assert changed_model.status_code == 503, changed_model.text
        assert changed_model.json()["error"]["code"] == "OCR_LOCAL_MODEL_PROFILE_UNAVAILABLE"
        weights.write_bytes(original)

        alternate = BytesIO()
        Image.new("RGB", (1024, 1024), (200, 23, 34)).save(alternate, format="PNG")
        monkeypatch.setattr(
            rasterization,
            "_convert_svg_to_png",
            lambda svg, width, height: (alternate.getvalue(), "test-raster/1"),
        )
        changed_raster = client.get(endpoint, headers=_headers())
        assert changed_raster.status_code == 409, changed_raster.text
        assert changed_raster.json()["error"]["code"] == "OCR_SOURCE_MISMATCH"


def test_ocr_evidence_bundle_exports_exact_pixels_and_unattested_receipt(
    ocr_paths, product_bytes, monkeypatch
):
    import base64

    calls = []

    def infer(image, **kwargs):
        calls.append(image.read_bytes())
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", infer)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        assert client.post(_url(doc), json=payload, headers=_headers()).status_code == 201
        endpoint = _url(doc) + "/" + payload["operation_id"] + "/evidence-bundle"
        assert client.get(endpoint).status_code == 401
        assert client.get(endpoint, headers=_headers(APPROVER)).status_code == 403

        response = client.get(endpoint, headers=_headers())
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        bundle = response.json()
        assert bundle["schema_version"] == 2
        assert bundle["evidence_kind"] == "LOCAL_OCR_UNATTESTED"
        approval = bundle["approval"]
        assert set(approval) == {
            "document_id",
            "revision",
            "approval_id",
            "spec_digest",
            "asset_manifest_digest",
            "renderer_version",
            "principal_id",
            "policy_digest",
            "created_at",
            "attributed_at",
            "is_current_head",
            "matches_current_snapshot",
        }
        assert approval["document_id"] == doc
        assert approval["revision"] == 1
        assert approval["approval_id"] == bundle["journal"]["approval_id"]
        assert approval["spec_digest"] == bundle["journal"]["spec_digest"]
        assert approval["asset_manifest_digest"] == bundle["journal"]["asset_manifest_digest"]
        assert approval["renderer_version"] == bundle["journal"]["renderer_version"]
        assert approval["principal_id"] == "approver"
        assert approval["principal_id"] != bundle["journal"]["principal_id"]
        assert len(approval["policy_digest"]) == 64
        assert approval["created_at"]
        assert approval["attributed_at"]
        assert approval["is_current_head"] is True
        assert approval["matches_current_snapshot"] is True
        png = base64.b64decode(bundle["png_base64"], validate=True)
        assert calls == [png]
        assert hashlib.sha256(png).hexdigest() == payload["png_sha256"]
        assert bundle["journal"]["png_sha256"] == payload["png_sha256"]
        assert bundle["comparison"]["svg_sha256"] == payload["svg_sha256"]
        assert bundle["journal"]["operation_id"] == payload["operation_id"]
        assert bundle["journal"]["observations"] == list(_ocr_lines())
        assert bundle["runtime_attested"] is False
        assert bundle["quality_verified"] is False
        assert bundle["release_ready"] is False
        digest = bundle.pop("bundle_sha256")
        canonical = json.dumps(
            bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        assert hashlib.sha256(canonical.encode("utf-8")).hexdigest() == digest
        assert EXPORTER not in canonical
        assert str(ocr_paths.parent) not in canonical
        repeated = client.get(endpoint, headers=_headers())
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["bundle_sha256"] == digest
        assert len(calls) == 1

        changed = client.post(
            f"/api/designs/{doc}/commands",
            json={
                "command_id": "cmd-ocr-evidence-bundle-stale",
                "expected_revision": 1,
                "actor": "user",
                "operations": [{"op": "set_text", "node_id": "title", "text": "新版标题"}],
            },
        )
        assert changed.status_code == 200, changed.text
        assert client.get(endpoint, headers=_headers()).status_code == 409
        assert len(calls) == 1


def test_ocr_evidence_bundle_refuses_missing_approval_attribution(
    ocr_paths, product_bytes, monkeypatch
):
    monkeypatch.setattr(ocr_runs, "recognize", lambda image, **kwargs: _ocr_lines())
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        assert client.post(_url(doc), json=payload, headers=_headers()).status_code == 201
        with sqlite3.connect(ocr_paths) as connection:
            connection.execute(
                "DELETE FROM design_approval_attributions WHERE document_id = ?", (doc,)
            )
        endpoint = _url(doc) + "/" + payload["operation_id"] + "/evidence-bundle"
        response = client.get(endpoint, headers=_headers())
        assert response.status_code == 409, response.text


def test_ocr_evidence_bundle_refuses_unknown_operation(ocr_paths, product_bytes, monkeypatch):
    def unavailable(image, **kwargs):
        raise OCRUnavailable("synthetic unavailable")

    monkeypatch.setattr(ocr_runs, "recognize", unavailable)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        first = client.post(_url(doc), json=payload, headers=_headers())
        assert first.status_code == 201, first.text
        assert first.json()["status"] == "UNAVAILABLE"
        endpoint = _url(doc) + "/" + payload["operation_id"] + "/evidence-bundle"
        response = client.get(endpoint, headers=_headers())
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "OCR_RUN_NOT_EXECUTED"


@pytest.mark.parametrize("drift", ["model", "journal"])
def test_ocr_comparison_rechecks_sources_after_rasterization(
    ocr_paths, product_bytes, monkeypatch, drift
):
    calls = []

    def infer(image, **kwargs):
        calls.append(1)
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", infer)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        assert client.post(_url(doc), json=payload, headers=_headers()).status_code == 201
        endpoint = _url(doc) + "/" + payload["operation_id"] + "/comparison-preview"
        original_converter = rasterization._convert_svg_to_png

        def drift_after_preflight(svg, width, height):
            if drift == "model":
                weights = ocr_paths.parent / "local-detector" / "weights.bin"
                weights.write_bytes(b"changed after comparison preflight")
            else:
                with sqlite3.connect(ocr_paths) as connection:
                    connection.execute(
                        "UPDATE design_ocr_runs SET observations_json = ? WHERE operation_id = ?",
                        (json.dumps([]), payload["operation_id"]),
                    )
                    runtime = connection.execute(
                        "SELECT runtime_json FROM design_ocr_runs WHERE operation_id = ?",
                        (payload["operation_id"],),
                    ).fetchone()[0]
                    updated_runtime = json.loads(runtime)
                    updated_runtime["line_count"] = 0
                    connection.execute(
                        "UPDATE design_ocr_runs SET runtime_json = ? WHERE operation_id = ?",
                        (json.dumps(updated_runtime), payload["operation_id"]),
                    )
            return original_converter(svg, width, height)

        monkeypatch.setattr(rasterization, "_convert_svg_to_png", drift_after_preflight)
        result = client.get(endpoint, headers=_headers())
        if drift == "model":
            assert result.status_code == 503, result.text
            assert result.json()["error"]["code"] == "OCR_LOCAL_MODEL_PROFILE_UNAVAILABLE"
        else:
            assert result.status_code == 409, result.text
            assert result.json()["error"]["code"] == "OCR_SOURCE_MISMATCH"
        assert calls == [1]


@pytest.mark.parametrize(
    ("price_bbox", "spatial_state", "price_box_state"),
    [
        (None, "BLOCKED", "MISSING_BBOX"),
        ([2, 65, 210, 115], "BOUNDS_ONLY_UNCALIBRATED", "BOX_PRESENT_UNCALIBRATED"),
    ],
)
def test_journaled_comparison_does_not_confuse_text_match_with_spatial_evidence(
    ocr_paths, product_bytes, monkeypatch, price_bbox, spatial_state, price_box_state
):
    lines = _ocr_lines()
    lines[1]["bbox"] = price_bbox
    monkeypatch.setattr(ocr_runs, "recognize", lambda image, **kwargs: lines)

    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        executed = client.post(_url(doc), json=payload, headers=_headers())
        assert executed.status_code == 201, executed.text
        assert executed.json()["status"] == "EXECUTED"

        endpoint = _url(doc) + "/" + payload["operation_id"] + "/comparison-preview"
        response = client.get(endpoint, headers=_headers())
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["declared_consistency"] == "MATCHES_EXPECTED"
        assert report["spatial_evidence_status"] == spatial_state
        by_field = {item["field"]: item for item in report["spatial_field_checks"]}
        assert by_field["price"]["status"] == price_box_state
        assert by_field["price"]["bbox"] == (
            price_bbox if spatial_state == "BOUNDS_ONLY_UNCALIBRATED" else None
        )
        assert len(report["journaled_observations_sha256"]) == 64
        assert len(report["spatial_comparison_fingerprint_sha256"]) == 64
        assert report["runtime_attested"] is False
        assert report["quality_verified"] is False
        assert report["release_ready"] is False


def test_journaled_comparison_exposes_non_authoritative_design_node_hints(
    ocr_paths, product_bytes, monkeypatch
):
    monkeypatch.setattr(ocr_runs, "recognize", lambda image, **kwargs: _ocr_lines())
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        executed = client.post(_url(doc), json=payload, headers=_headers())
        assert executed.status_code == 201, executed.text
        response = client.get(
            _url(doc) + "/" + payload["operation_id"] + "/comparison-preview",
            headers=_headers(),
        )
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["design_node_overlap_schema_version"] == 1
        assert len(report["design_node_overlap_checks"]) == 3
        assert {item["field"] for item in report["design_node_overlap_checks"]} == {
            "title",
            "price",
            "cta",
        }
        assert report["design_node_overlap_status"] in {"BLOCKED", "OVERLAP_ONLY_UNCALIBRATED"}
        assert len(report["design_node_overlap_fingerprint_sha256"]) == 64
        assert report["runtime_attested"] is False
        assert report["quality_verified"] is False
        assert report["release_ready"] is False


def test_journaled_comparison_fingerprint_covers_original_bbox(
    ocr_paths, product_bytes, monkeypatch
):
    monkeypatch.setattr(ocr_runs, "recognize", lambda image, **kwargs: _ocr_lines())
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        assert client.post(_url(doc), json=payload, headers=_headers()).status_code == 201
        endpoint = _url(doc) + "/" + payload["operation_id"] + "/comparison-preview"
        before = client.get(endpoint, headers=_headers()).json()

        # Deliberate local journal rewrite models the absence of independent
        # attestation; the new diagnostic digest must bind even box-only edits.
        with sqlite3.connect(ocr_paths) as connection:
            old = connection.execute(
                "SELECT observations_json FROM design_ocr_runs WHERE operation_id = ?",
                (payload["operation_id"],),
            ).fetchone()[0]
            rows = json.loads(old)
            rows[1]["bbox"][0] += 1
            connection.execute(
                "UPDATE design_ocr_runs SET observations_json = ? WHERE operation_id = ?",
                (json.dumps(rows, ensure_ascii=False), payload["operation_id"]),
            )
        after_response = client.get(endpoint, headers=_headers())
        assert after_response.status_code == 200, after_response.text
        after = after_response.json()
        assert before["observations_sha256"] == after["observations_sha256"]
        assert before["journaled_observations_sha256"] != after["journaled_observations_sha256"]
        assert (
            before["spatial_comparison_fingerprint_sha256"]
            != after["spatial_comparison_fingerprint_sha256"]
        )
        assert after["quality_verified"] is False


@pytest.mark.parametrize(
    "corrupted_bbox",
    [
        [True, 65, 210, 115],
        [10, 65, 210, float("nan")],
    ],
)
def test_journaled_comparison_rejects_corrupted_stored_geometry(
    ocr_paths, product_bytes, monkeypatch, corrupted_bbox
):
    monkeypatch.setattr(ocr_runs, "recognize", lambda image, **kwargs: _ocr_lines())
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        assert client.post(_url(doc), json=payload, headers=_headers()).status_code == 201
        with sqlite3.connect(ocr_paths) as connection:
            source = connection.execute(
                "SELECT observations_json FROM design_ocr_runs WHERE operation_id = ?",
                (payload["operation_id"],),
            ).fetchone()[0]
            lines = json.loads(source)
            lines[1]["bbox"] = corrupted_bbox
            connection.execute(
                "UPDATE design_ocr_runs SET observations_json = ? WHERE operation_id = ?",
                (json.dumps(lines, ensure_ascii=False), payload["operation_id"]),
            )
        endpoint = _url(doc) + "/" + payload["operation_id"] + "/comparison-preview"
        response = client.get(endpoint, headers=_headers())
        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "OCR_SOURCE_MISMATCH"


@pytest.mark.parametrize("journal_column", ["observations_json", "runtime_json"])
def test_corrupted_ocr_journal_json_fails_closed_on_read(
    ocr_paths, product_bytes, monkeypatch, journal_column
):
    monkeypatch.setattr(ocr_runs, "recognize", lambda image, **kwargs: _ocr_lines())
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        response = client.post(_url(doc), json=payload, headers=_headers())
        assert response.status_code == 201, response.text
        with sqlite3.connect(ocr_paths) as connection:
            connection.execute(
                f"UPDATE design_ocr_runs SET {journal_column} = ? WHERE operation_id = ?",
                ("{bad-json", payload["operation_id"]),
            )
        lookup = client.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert lookup.status_code == 409, lookup.text
        assert lookup.json()["error"]["code"] == "OCR_SOURCE_MISMATCH"
        preview = client.get(
            _url(doc) + "/" + payload["operation_id"] + "/comparison-preview",
            headers=_headers(),
        )
        assert preview.status_code == 409, preview.text
        assert preview.json()["error"]["code"] == "OCR_SOURCE_MISMATCH"


@pytest.mark.parametrize(
    "invalid_bbox",
    [
        [2, 65, 2, 115],  # zero-width candidate
        [2, 65, 1030, 115],  # beyond the approved 1024px raster
        [2, 65, 210, 1025],  # beyond the approved raster height
        [2, 115, 210, 65],  # inverted vertical extent
    ],
)
def test_unusable_ocr_geometry_is_not_recorded_as_executed(
    ocr_paths, product_bytes, monkeypatch, invalid_bbox
):
    calls = []
    lines = _ocr_lines()
    lines[1]["bbox"] = invalid_bbox

    def invalid_engine_output(image, **kwargs):
        calls.append(image.read_bytes())
        return lines

    monkeypatch.setattr(ocr_runs, "recognize", invalid_engine_output)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        first = client.post(_url(doc), json=payload, headers=_headers())
        assert first.status_code == 201, first.text
        assert first.json()["status"] == "UNKNOWN"
        assert first.json()["reason"] == "OCR_EXECUTION_AMBIGUOUS"
        assert first.json()["observations"] == []
        assert first.json()["quality_verified"] is False
        assert first.json()["release_ready"] is False

        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200
        assert replay.json()["status"] == "UNKNOWN"
        assert replay.json()["replayed"] is True
        assert len(calls) == 1

    with sqlite3.connect(ocr_paths) as connection:
        row = connection.execute(
            "SELECT status, observations_json FROM design_ocr_runs WHERE operation_id = ?",
            (payload["operation_id"],),
        ).fetchone()
        assert row == ("UNKNOWN", None)


@pytest.mark.parametrize("mutation", ["png_bytes", "rasterizer", "raster_unavailable"])
def test_postflight_ocr_raster_drift_is_unknown_and_cannot_reinvoke(
    ocr_paths, product_bytes, monkeypatch, mutation
):
    """OCR output must match both the originally approved pixels and rasterizer."""
    original_converter = rasterization._convert_svg_to_png
    model_calls = []

    def changed_converter(svg, width, height):
        if mutation == "raster_unavailable":
            raise rasterization.RasterUnavailable("postflight renderer unavailable")
        png, engine = original_converter(svg, width, height)
        if mutation == "rasterizer":
            return png, "test-raster/changed"
        with BytesIO() as buffer:
            Image.new("RGB", (width, height), (22, 33, 44)).save(buffer, "PNG")
            return buffer.getvalue(), engine

    def infer(image, **kwargs):
        model_calls.append(image.read_bytes())
        monkeypatch.setattr(rasterization, "_convert_svg_to_png", changed_converter)
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", infer)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        first = client.post(_url(doc), json=payload, headers=_headers())
        assert first.status_code == 201, first.text
        assert first.json()["status"] == "UNKNOWN"
        assert first.json()["reason"] == "SOURCE_CHANGED"
        assert first.json()["observations"] == []
        assert first.json()["runtime"] is None
        assert first.json()["quality_verified"] is False
        assert first.json()["release_ready"] is False

        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200, replay.text
        assert replay.json()["status"] == "UNKNOWN"
        assert replay.json()["replayed"] is True
        assert len(model_calls) == 1

    with sqlite3.connect(ocr_paths) as connection:
        row = connection.execute(
            "SELECT status, observations_json, runtime_json FROM design_ocr_runs"
            " WHERE operation_id = ?",
            (payload["operation_id"],),
        ).fetchone()
        assert row == ("UNKNOWN", None, None)


@pytest.mark.parametrize(
    "corruption",
    [
        "observation_extra_field",
        "observation_duplicate_key",
        "observation_non_finite_score",
        "runtime_claims_attestation",
        "runtime_extra_authority",
        "runtime_line_count_mismatch",
        "runtime_timing_partial",
        "runtime_timing_naive",
        "runtime_timing_reversed",
        "runtime_timing_bool",
        "missing_runtime_for_pinned_model",
        "unknown_retains_observations",
        "unavailable_retains_runtime",
    ],
)
def test_corrupt_ocr_journal_is_never_replayed_as_valid_evidence(
    ocr_paths, product_bytes, monkeypatch, corruption
):
    calls = []

    def fake_recognize(path, **kwargs):
        calls.append(path.read_bytes())
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", fake_recognize)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        created = client.post(_url(doc), json=payload, headers=_headers())
        assert created.status_code == 201, created.text
        assert created.json()["status"] == "EXECUTED"
        assert len(calls) == 1

        with sqlite3.connect(ocr_paths) as connection:
            observations = connection.execute(
                "SELECT observations_json FROM design_ocr_runs WHERE operation_id = ?",
                (payload["operation_id"],),
            ).fetchone()[0]
            runtime = connection.execute(
                "SELECT runtime_json FROM design_ocr_runs WHERE operation_id = ?",
                (payload["operation_id"],),
            ).fetchone()[0]
            runtime_data = json.loads(runtime)

            if corruption == "observation_extra_field":
                connection.execute(
                    "UPDATE design_ocr_runs SET observations_json = ? WHERE operation_id = ?",
                    (
                        json.dumps(
                            [{**json.loads(observations)[0], "release_ready": True}]
                            + json.loads(observations)[1:]
                        ),
                        payload["operation_id"],
                    ),
                )
            elif corruption == "observation_duplicate_key":
                connection.execute(
                    "UPDATE design_ocr_runs SET observations_json = ? WHERE operation_id = ?",
                    (
                        '[{"text":"safe","text":"spoofed","score":0.9,"bbox":null}]',
                        payload["operation_id"],
                    ),
                )
            elif corruption == "observation_non_finite_score":
                connection.execute(
                    "UPDATE design_ocr_runs SET observations_json = ? WHERE operation_id = ?",
                    (
                        '[{"text":"not-finite","score":1e999,"bbox":null}]',
                        payload["operation_id"],
                    ),
                )
            elif corruption == "runtime_claims_attestation":
                runtime_data["attested"] = True
                connection.execute(
                    "UPDATE design_ocr_runs SET runtime_json = ? WHERE operation_id = ?",
                    (json.dumps(runtime_data), payload["operation_id"]),
                )
            elif corruption == "runtime_extra_authority":
                runtime_data["release_ready"] = True
                connection.execute(
                    "UPDATE design_ocr_runs SET runtime_json = ? WHERE operation_id = ?",
                    (json.dumps(runtime_data), payload["operation_id"]),
                )
            elif corruption == "runtime_line_count_mismatch":
                runtime_data["line_count"] = 2
                connection.execute(
                    "UPDATE design_ocr_runs SET runtime_json = ? WHERE operation_id = ?",
                    (json.dumps(runtime_data), payload["operation_id"]),
                )
            elif corruption == "runtime_timing_partial":
                runtime_data.pop("inference_finished_at", None)
                connection.execute(
                    "UPDATE design_ocr_runs SET runtime_json = ? WHERE operation_id = ?",
                    (json.dumps(runtime_data), payload["operation_id"]),
                )
            elif corruption == "runtime_timing_naive":
                runtime_data["inference_started_at"] = "2026-11-23T03:00:00"
                connection.execute(
                    "UPDATE design_ocr_runs SET runtime_json = ? WHERE operation_id = ?",
                    (json.dumps(runtime_data), payload["operation_id"]),
                )
            elif corruption == "runtime_timing_reversed":
                runtime_data["inference_finished_at"] = "2026-11-23T02:59:59+00:00"
                connection.execute(
                    "UPDATE design_ocr_runs SET runtime_json = ? WHERE operation_id = ?",
                    (json.dumps(runtime_data), payload["operation_id"]),
                )
            elif corruption == "runtime_timing_bool":
                runtime_data["inference_elapsed_ms"] = True
                connection.execute(
                    "UPDATE design_ocr_runs SET runtime_json = ? WHERE operation_id = ?",
                    (json.dumps(runtime_data), payload["operation_id"]),
                )
            elif corruption == "missing_runtime_for_pinned_model":
                connection.execute(
                    "UPDATE design_ocr_runs SET runtime_json = NULL WHERE operation_id = ?",
                    (payload["operation_id"],),
                )
            elif corruption == "unknown_retains_observations":
                connection.execute(
                    "UPDATE design_ocr_runs SET status = 'UNKNOWN' WHERE operation_id = ?",
                    (payload["operation_id"],),
                )
            elif corruption == "unavailable_retains_runtime":
                connection.execute(
                    "UPDATE design_ocr_runs SET status = 'UNAVAILABLE' WHERE operation_id = ?",
                    (payload["operation_id"],),
                )

        status = client.get(
            _url(doc) + "/" + payload["operation_id"],
            headers=_headers(),
        )
        expected_code = (
            "OCR_SOURCE_MISMATCH"
            if corruption.startswith("observation_")
            else "OCR_JOURNAL_CORRUPT"
        )
        assert status.status_code == 409, status.text
        assert status.json()["error"]["code"] == expected_code

        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 409, replay.text
        assert replay.json()["error"]["code"] == expected_code
        assert len(calls) == 1


def test_legacy_runtime_schema_remains_readable_after_timing_extension(
    ocr_paths, product_bytes, monkeypatch
):
    monkeypatch.setattr(ocr_runs, "recognize", lambda image, **kwargs: _ocr_lines())
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        created = client.post(_url(doc), json=payload, headers=_headers())
        assert created.status_code == 201, created.text
        with sqlite3.connect(ocr_paths) as connection:
            runtime = connection.execute(
                "SELECT runtime_json FROM design_ocr_runs WHERE operation_id = ?",
                (payload["operation_id"],),
            ).fetchone()[0]
            runtime_data = json.loads(runtime)
            for key in (
                "inference_started_at",
                "inference_finished_at",
                "inference_elapsed_ms",
            ):
                runtime_data.pop(key, None)
            connection.execute(
                "UPDATE design_ocr_runs SET runtime_json = ? WHERE operation_id = ?",
                (json.dumps(runtime_data), payload["operation_id"]),
            )
        replay = client.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert replay.status_code == 200, replay.text
        assert replay.json()["runtime"] == runtime_data


def test_duplicate_model_profile_keys_are_rejected_before_operation_admission(
    ocr_paths, product_bytes, monkeypatch
):
    import os

    raw = os.environ["POSTER_DESIGN_OCR_MODEL_CONFIG_JSON"]
    assert '"schema_version": 1' in raw
    monkeypatch.setenv(
        "POSTER_DESIGN_OCR_MODEL_CONFIG_JSON",
        raw.replace('"schema_version": 1', '"schema_version": 0, "schema_version": 1', 1),
    )
    calls = []
    monkeypatch.setattr(
        ocr_runs, "recognize", lambda path, **kwargs: calls.append(1) or _ocr_lines()
    )

    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        response = client.post(_url(doc), json=payload, headers=_headers())
        assert response.status_code == 503, response.text
        assert response.json()["error"]["code"] == "OCR_LOCAL_MODEL_PROFILE_UNAVAILABLE"
        assert calls == []
        with sqlite3.connect(ocr_paths) as connection:
            count = connection.execute(
                "SELECT count(*) FROM design_ocr_runs WHERE operation_id = ?",
                (payload["operation_id"],),
            ).fetchone()[0]
        assert count == 0


@pytest.mark.parametrize("drift_phase", ["lock_entry", "inference"])
def test_transient_model_drift_inside_engine_lock_cannot_be_certified(
    ocr_paths, product_bytes, monkeypatch, drift_phase
):
    """Restore the pinned bytes on unlock; checks outside the lock miss drift."""
    weights = ocr_paths.parent / "local-detector" / "weights.bin"
    original = weights.read_bytes()
    calls = []

    class DriftWindow:
        def __enter__(self):
            if drift_phase == "lock_entry":
                weights.write_bytes(b"changed while waiting for engine lock")
            return self

        def __exit__(self, *_):
            weights.write_bytes(original)

    def infer(image, **kwargs):
        calls.append(1)
        if drift_phase == "inference":
            weights.write_bytes(b"changed during inference")
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "_LOCAL_OCR_ENGINE_LOCK", DriftWindow())
    monkeypatch.setattr(ocr_runs, "recognize", infer)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        first = client.post(_url(doc), json=payload, headers=_headers())
        assert first.status_code == 201, first.text
        assert first.json()["status"] == "UNKNOWN"
        assert first.json()["reason"] == "MODEL_PROFILE_CHANGED"
        assert first.json()["observations"] == []
        assert first.json()["runtime"] is None
        assert first.json()["release_ready"] is False
        assert weights.read_bytes() == original
        expected_calls = [] if drift_phase == "lock_entry" else [1]
        assert calls == expected_calls

        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200, replay.text
        assert replay.json()["status"] == "UNKNOWN"
        assert replay.json()["replayed"] is True
        assert calls == expected_calls


def test_model_drift_invalidates_cached_engine_before_next_operation(
    ocr_paths, product_bytes, monkeypatch
):
    """A rejected run must not leave its potentially tainted engine reusable."""
    import sys
    from types import SimpleNamespace

    from app import ocr_provider

    weights = ocr_paths.parent / "local-detector" / "weights.bin"
    original = weights.read_bytes()
    created = []
    predictions = []

    class FakeOCR:
        def __init__(self, **kwargs):
            if not created:
                # Simulate drift during initial model load, after pin verification.
                weights.write_bytes(b"transient unpinned weights")
            self.loaded = weights.read_bytes()
            created.append(self.loaded)

        def predict(self, path):
            predictions.append(self.loaded)
            return [
                {
                    "res": {
                        "rec_texts": ["双十一牙刷"],
                        "rec_scores": [0.99],
                        "rec_boxes": [[2, 4, 210, 55]],
                    }
                }
            ]

    monkeypatch.setitem(sys.modules, "paddleocr", SimpleNamespace(PaddleOCR=FakeOCR))
    ocr_provider._local_engine.cache_clear()
    try:
        with TestClient(app) as client:
            doc, payload = _prepare(client, product_bytes)
            first = client.post(_url(doc), json=payload, headers=_headers())
            assert first.status_code == 201, first.text
            assert first.json()["status"] == "UNKNOWN"
            assert first.json()["reason"] == "MODEL_PROFILE_CHANGED"
            assert first.json()["observations"] == []

            weights.write_bytes(original)
            replay = client.post(_url(doc), json=payload, headers=_headers())
            assert replay.status_code == 200, replay.text
            assert replay.json()["status"] == "UNKNOWN"
            assert len(predictions) == 1

            next_payload = {**payload, "operation_id": "ocr_" + uuid.uuid4().hex}
            second = client.post(_url(doc), json=next_payload, headers=_headers())
            assert second.status_code == 201, second.text
            assert second.json()["status"] == "EXECUTED"
            assert second.json()["quality_verified"] is False
            assert second.json()["release_ready"] is False
            assert created == [b"transient unpinned weights", original]
            assert predictions == created
    finally:
        weights.write_bytes(original)
        ocr_provider._local_engine.cache_clear()


@pytest.mark.parametrize(
    "mutation",
    [
        "none",
        "legacy_v1",
        "png",
        "journal",
        "trust_flag",
        "report",
        "duplicate",
        "anchor",
        "layout_bbox",
        "layout_fraction",
        "layout_status",
        "approval_missing",
        "approval_identity",
        "approval_principal",
        "approval_policy",
        "approval_policy_mismatch",
    ],
)
def test_offline_evidence_verifier_rechecks_bundle(
    ocr_paths, product_bytes, monkeypatch, tmp_path, capsys, mutation
):
    from scripts.verify_ocr_evidence_bundle import main

    monkeypatch.setattr(ocr_runs, "recognize", lambda image, **kwargs: _ocr_lines())
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        assert client.post(_url(doc), json=payload, headers=_headers()).status_code == 201
        endpoint = _url(doc) + "/" + payload["operation_id"] + "/evidence-bundle"
        response = client.get(endpoint, headers=_headers())
        assert response.status_code == 200, response.text
        bundle = response.json()

    # A recomputed outer digest cannot conceal inconsistent internal fields.
    if mutation == "legacy_v1":
        bundle.pop("approval")
        bundle["schema_version"] = 1
    elif mutation == "png":
        bundle["png_base64"] = "YWJj"
    elif mutation == "journal":
        bundle["journal"]["observations"][0]["text"] = "篡改标题"
    elif mutation == "trust_flag":
        bundle["comparison"]["quality_verified"] = True
    elif mutation == "report":
        bundle["comparison"]["field_checks"][0]["matched_line_index"] = 1
    elif mutation == "approval_missing":
        bundle.pop("approval")
    elif mutation == "approval_identity":
        bundle["approval"]["revision"] += 1
    elif mutation == "approval_principal":
        bundle["approval"]["principal_id"] = bundle["journal"]["principal_id"]
    elif mutation == "approval_policy":
        bundle["approval"]["policy_digest"] = "invalid"
    elif mutation == "approval_policy_mismatch":
        bundle["approval"]["policy_digest"] = (
            "0" * 64 if bundle["policy_digest"] != "0" * 64 else "1" * 64
        )
    elif mutation.startswith("layout_"):
        report = bundle["comparison"]
        finding = report["design_node_overlap_checks"][0]
        if mutation == "layout_bbox":
            finding["ocr_bbox"] = [1, 1, 2, 2]
        elif mutation == "layout_fraction":
            finding["overlap_fraction"] = 2.0
        else:
            report["design_node_overlap_status"] = (
                "BLOCKED"
                if report["design_node_overlap_status"] == "OVERLAP_ONLY_UNCALIBRATED"
                else "OVERLAP_ONLY_UNCALIBRATED"
            )
        # Even an internally rehashed layout claim must obey geometry and
        # agree with the recomputed spatial result.
        layout_input = {
            "schema_version": 1,
            "spatial_source_sha256": report["spatial_source_sha256"],
            "canvas": bundle["canvas"],
            "design_node_overlap_status": report["design_node_overlap_status"],
            "design_node_overlap_checks": report["design_node_overlap_checks"],
        }
        layout_json = json.dumps(
            layout_input, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        report["design_node_overlap_fingerprint_sha256"] = hashlib.sha256(
            layout_json.encode("utf-8")
        ).hexdigest()

    bundle.pop("bundle_sha256")
    canonical = json.dumps(
        bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    bundle["bundle_sha256"] = digest
    raw = json.dumps(bundle, ensure_ascii=False)
    if mutation == "duplicate":
        raw = '{"schema_version":' + str(bundle["schema_version"]) + "," + raw[1:]
    path = tmp_path / "bundle.json"
    path.write_text(raw, encoding="utf-8")
    expected = "0" * 64 if mutation == "anchor" else digest
    code = main(["--bundle", str(path), "--expected-sha256", expected])
    captured = capsys.readouterr()
    if mutation in ("none", "legacy_v1"):
        assert code == 0
        result = json.loads(captured.out)
        assert result["status"] == "CONSISTENT_LOCAL_EVIDENCE_ONLY"
        assert result["bundle_sha256"] == digest
        assert result["approval_attribution_consistent"] is (mutation == "none")
        assert result["runtime_attested"] is False
        assert result["quality_verified"] is False
        assert result["release_ready"] is False
    else:
        assert code == 2
        assert captured.out == ""


@pytest.mark.parametrize(
    "outcome",
    [
        "success",
        "baseline",
        "unavailable",
        "ack_loss",
        "stale_accepted",
        "malformed_line",
        "duplicate_status",
        "invalid_score",
        "invalid_timing",
        "bool_revision",
    ],
)
def test_manual_design_ocr_smoke_preserves_single_operation(
    ocr_paths, tmp_path, monkeypatch, outcome
):
    import httpx

    from scripts.run_design_ocr_smoke import SmokeError, run_smoke

    malformed_outcomes = (
        "malformed_line",
        "duplicate_status",
        "invalid_score",
        "invalid_timing",
        "bool_revision",
    )
    calls = []

    def recognize(image, **kwargs):
        calls.append(1)
        if outcome == "unavailable":
            raise OCRUnavailable("synthetic unavailable")
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", recognize)
    output = tmp_path / "smoke"
    anchor = tmp_path / "separate-digest.txt"
    with TestClient(app) as client:
        from contextlib import nullcontext

        original_stream = client.stream
        exported = []

        def stream(method, url, **kwargs):
            if method == "GET" and url.endswith("/evidence-bundle"):
                exported.append(url)
                if outcome == "stale_accepted" and len(exported) == 2:
                    return nullcontext(httpx.Response(200, json={}))
            if outcome == "ack_loss" and method == "POST" and url.endswith("/ocr-runs"):
                # Commit the model operation, then simulate the response being lost.
                client.post(url, **kwargs)
                raise httpx.ReadTimeout("synthetic lost response")
            if outcome in malformed_outcomes and method == "POST" and url.endswith("/ocr-runs"):
                response = client.post(url, **kwargs)
                assert response.status_code == 201
                journal = response.json()
                if outcome == "duplicate_status":
                    raw = '{"status":"UNKNOWN",' + response.text[1:]
                    return nullcontext(httpx.Response(201, content=raw))
                if outcome == "malformed_line":
                    journal["observations"] = [None]
                elif outcome == "invalid_score":
                    journal["observations"][0]["score"] = 2.0
                elif outcome == "invalid_timing":
                    journal["runtime"]["inference_elapsed_ms"] = -1
                else:
                    journal["revision"] = True
                return nullcontext(httpx.Response(201, json=journal))
            return original_stream(method, url, **kwargs)

        monkeypatch.setattr(client, "stream", stream)
        if outcome == "success":
            report = run_smoke(client, output, anchor, APPROVER, EXPORTER)
            assert report["status"] == "LOCAL_SMOKE_CONSISTENT_UNATTESTED"
            assert report["release_ready"] is False
            assert report["stale_revision_rejected"] is True
            assert len(exported) == 2
            assert (output / "evidence.json").exists()
            stale = json.loads((output / "stale-rejection.json").read_text())
            assert stale == {"http_status": 409, "code": "REVISION_CONFLICT"}
            assert anchor.read_text().strip() == report["bundle_sha256"]
        elif outcome == "baseline":
            report = run_smoke(client, output, anchor, APPROVER, EXPORTER, keep_approved=True)
            assert report["status"] == "LOCAL_BASELINE_CONSISTENT_UNATTESTED"
            assert report["stale_revision_rejected"] is False
            assert report["release_ready"] is False
            assert report["quality_verified"] is False
            assert report["runtime_attested"] is False
            assert len(exported) == 1
            assert not (output / "stale-rejection.json").exists()
            assert anchor.read_text().strip() == report["bundle_sha256"]
            current = client.get(exported[0], headers={"Authorization": "Bearer " + EXPORTER})
            assert current.status_code == 200
            assert current.json()["bundle_sha256"] == report["bundle_sha256"]
        else:
            with pytest.raises(SmokeError):
                run_smoke(client, output, anchor, APPROVER, EXPORTER)
            report = json.loads((output / "outcome.json").read_text())
            assert report["status"] == "INCOMPLETE"
            assert (
                report["execution_state"]
                == {
                    "ack_loss": "UNKNOWN",
                    "unavailable": "UNAVAILABLE",
                    "stale_accepted": "EXECUTED",
                    "malformed_line": "UNKNOWN",
                    "duplicate_status": "UNKNOWN",
                    "invalid_score": "UNKNOWN",
                    "invalid_timing": "UNKNOWN",
                    "bool_revision": "UNKNOWN",
                }[outcome]
            )
            if outcome == "stale_accepted":
                assert report["stage"] == "stale_revision_probe"
            if outcome in malformed_outcomes:
                assert report["stage"] == "submit"
                assert exported == []
            assert not anchor.exists()
        assert calls == [1]
        request = json.loads((output / "operation-request.json").read_text())
        assert request["operation_id"].startswith("ocr_")
        assert APPROVER not in (output / "outcome.json").read_text()
        assert EXPORTER not in (output / "outcome.json").read_text()
        if outcome == "ack_loss":
            from scripts.reconcile_ocr_smoke import reconcile

            source = json.loads((output / "source.json").read_text())
            original = (output / "outcome.json").read_bytes()
            recovered = reconcile(client, source, request, report, EXPORTER)
            assert recovered["observed_journal_status"] == "EXECUTED"
            assert recovered["operation_id"] == request["operation_id"]
            assert recovered["original_execution_state"] == "UNKNOWN"
            assert recovered["retry_authorized"] is False
            assert recovered["runtime_attested"] is False
            assert recovered["quality_verified"] is False
            assert recovered["release_ready"] is False
            assert (output / "outcome.json").read_bytes() == original
            assert not anchor.exists()
            assert calls == [1]


@pytest.mark.parametrize("drift", ["model", "asset", "none"])
def test_read_only_ocr_drift_probe(ocr_paths, product_bytes, monkeypatch, tmp_path, drift):
    from scripts.probe_ocr_source_drift import probe_drift
    from scripts.run_design_ocr_smoke import SmokeError

    calls = []

    def infer(image, **kwargs):
        calls.append(1)
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", infer)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        endpoint = _url(doc) + "/" + payload["operation_id"]
        response = client.post(_url(doc), json=payload, headers=_headers())
        assert response.status_code == 201
        baseline = client.get(endpoint + "/evidence-bundle", headers=_headers())
        assert baseline.status_code == 200
        digest = baseline.json()["bundle_sha256"]
        if drift == "model":
            (ocr_paths.parent / "local-detector" / "weights.bin").write_bytes(b"changed")
        elif drift == "asset":
            assets = list((ocr_paths.parent / "design-assets").iterdir())
            assert len(assets) == 1
            assets[0].write_bytes(b"changed")

        if drift == "none":
            with pytest.raises(SmokeError):
                probe_drift(client, baseline.content, digest, EXPORTER, "model")
        else:
            result = probe_drift(client, baseline.content, digest, EXPORTER, drift)
            assert result["status"] == "SOURCE_DRIFT_REJECTED_UNATTESTED"
            assert result["journal_unchanged"] is True
            assert result["release_ready"] is False
            assert result["operation_id"] == payload["operation_id"]
            assert (
                result["error_code"]
                == {
                    "model": "OCR_LOCAL_MODEL_PROFILE_UNAVAILABLE",
                    "asset": "ASSET_INVALID",
                }[drift]
            )
        assert calls == [1]


@pytest.mark.parametrize("drift", ["model", "asset"])
def test_smoke_retains_approved_baseline_for_drift(ocr_paths, tmp_path, monkeypatch, drift):
    from scripts.probe_ocr_source_drift import probe_drift
    from scripts.run_design_ocr_smoke import run_smoke

    calls = []

    def recognize(image, **kwargs):
        calls.append(1)
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", recognize)
    output = tmp_path / "smoke"
    anchor = tmp_path / "separate-digest.txt"
    with TestClient(app) as client:
        report = run_smoke(client, output, anchor, APPROVER, EXPORTER, keep_approved=True)
        assert report["status"] == "LOCAL_BASELINE_CONSISTENT_UNATTESTED"
        assert report["execution_state"] == "EXECUTED"
        assert report["stale_revision_rejected"] is False
        assert report["release_ready"] is False
        assert not (output / "stale-rejection.json").exists()
        baseline = (output / "evidence.json").read_bytes()
        digest = anchor.read_text().strip()
        assert digest == report["bundle_sha256"]
        if drift == "model":
            (ocr_paths.parent / "local-detector" / "weights.bin").write_bytes(b"changed")
        else:
            assets = list((ocr_paths.parent / "design-assets").iterdir())
            assert len(assets) == 1
            assets[0].write_bytes(b"changed")
        observed = probe_drift(client, baseline, digest, EXPORTER, drift)
        assert observed["status"] == "SOURCE_DRIFT_REJECTED_UNATTESTED"
        assert observed["operation_id"] == report["operation_id"]
        assert observed["journal_unchanged"] is True
        assert observed["release_ready"] is False
        assert calls == [1]


@pytest.mark.parametrize(
    "mutation",
    [
        "invalid_png",
        "wrong_media_type",
        "png_signature_only",
        "truncated_png",
        "corrupt_png_crc",
        "oversized_png",
        "oversized_pixels",
        "animated_png",
        "trailing_png_data",
        "duplicate_iend",
    ],
)
def test_manual_ocr_smoke_rejects_untrusted_raster_before_inference(
    ocr_paths, tmp_path, monkeypatch, mutation
):
    """A matching server-supplied digest does not prove the body is a PNG."""
    from contextlib import nullcontext

    import httpx

    from scripts.run_design_ocr_smoke import SmokeError, run_smoke

    # The rejection must happen before any provider call; never run a model
    # even if the pre-fix path incorrectly reaches OCR submission.
    inference_calls = []

    def recognize(image, **kwargs):
        inference_calls.append(1)
        return _ocr_lines()

    monkeypatch.setattr(ocr_runs, "recognize", recognize)
    output = tmp_path / "invalid-raster-smoke"
    anchor = tmp_path / "invalid-raster-digest.txt"
    submitted = []
    with TestClient(app) as client:
        original_stream = client.stream

        def stream(method, url, **kwargs):
            if method == "GET" and url.endswith("/approved.png"):
                raster = client.get(url, **kwargs)
                assert raster.status_code == 200
                headers = dict(raster.headers)
                body = raster.content
                if mutation == "invalid_png":
                    body = b"not-a-png"
                elif mutation == "png_signature_only":
                    body = b"\x89PNG\r\n\x1a\n" + b"forged"
                elif mutation == "truncated_png":
                    body = body[:24]
                elif mutation == "corrupt_png_crc":
                    tampered = bytearray(body)
                    tampered[-16] ^= 0x01
                    body = bytes(tampered)
                elif mutation == "oversized_png":
                    image_bytes = BytesIO()
                    Image.new("RGB", (4097, 64), "white").save(image_bytes, format="PNG")
                    body = image_bytes.getvalue()
                elif mutation == "oversized_pixels":
                    image_bytes = BytesIO()
                    Image.new("RGB", (3000, 3000), "white").save(image_bytes, format="PNG")
                    body = image_bytes.getvalue()
                elif mutation == "animated_png":
                    image_bytes = BytesIO()
                    Image.new("RGB", (1024, 1024), "white").save(
                        image_bytes,
                        format="PNG",
                        save_all=True,
                        append_images=[Image.new("RGB", (1024, 1024), "black")],
                        duration=100,
                        loop=0,
                    )
                    body = image_bytes.getvalue()
                elif mutation == "trailing_png_data":
                    body += b"not-part-of-the-approved-png"
                elif mutation == "duplicate_iend":
                    body += bytes.fromhex("0000000049454e44ae426082")
                else:
                    headers["content-type"] = "application/octet-stream"
                if mutation != "wrong_media_type":
                    headers["x-raster-png-sha256"] = hashlib.sha256(body).hexdigest()
                return nullcontext(httpx.Response(200, content=body, headers=headers))
            if method == "POST" and url.endswith("/ocr-runs"):
                submitted.append(url)
            return original_stream(method, url, **kwargs)

        monkeypatch.setattr(client, "stream", stream)
        with pytest.raises(SmokeError):
            run_smoke(client, output, anchor, APPROVER, EXPORTER)

    outcome = json.loads((output / "outcome.json").read_text())
    assert outcome["status"] == "INCOMPLETE"
    assert outcome["stage"] == "raster"
    assert outcome["execution_state"] == "NOT_SUBMITTED"
    assert not (output / "approved.png").exists()
    assert not (output / "operation-request.json").exists()
    assert not anchor.exists()
    assert submitted == []
    assert inference_calls == []


def test_background_mask_preview_requires_current_approved_pixels(
    ocr_paths, product_bytes, monkeypatch
):
    def convert(svg, width, height):
        image = Image.new("RGB" if b"data-page-background" in svg else "RGBA", (width, height))
        if image.mode == "RGBA":
            image.putpixel((100, 100), (0, 0, 0, 128))
        stream = BytesIO()
        image.save(stream, format="PNG")
        return stream.getvalue(), "test-raster/1"

    monkeypatch.setattr(rasterization, "_convert_svg_to_png", convert)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        endpoint = f"/api/designs/{doc}/revisions/1/background-mask.png"
        params = {key: payload[key] for key in ("svg_sha256", "png_sha256")}
        assert client.get(endpoint, params=params).status_code == 401
        forbidden = client.get(endpoint, params=params, headers=_headers(APPROVER))
        assert forbidden.status_code == 403
        response = client.get(endpoint, params=params, headers=_headers())
        assert response.status_code == 200, response.text
        assert response.headers["x-mask-sha256"] == hashlib.sha256(response.content).hexdigest()
        assert int(response.headers["x-mask-editable-pixels"]) == 1024**2 - 25
        assert response.headers["x-design-release-ready"] == "false"
        with Image.open(BytesIO(response.content)) as mask:
            assert mask.mode == "L"
            assert mask.getpixel((100, 100)) == 0
            assert mask.getpixel((103, 103)) == 255
        mismatch = client.get(
            endpoint, params={**params, "png_sha256": "0" * 64}, headers=_headers()
        )
        assert mismatch.status_code == 409


def test_joint_repair_reads_both_real_journals(ocr_paths, product_bytes, monkeypatch):
    monkeypatch.setenv("POSTER_DESIGN_VLM_RUNS_ENABLED", "1")
    monkeypatch.setenv(
        "POSTER_DESIGN_VLM_MODEL_CONFIG_JSON",
        json.dumps({"schema_version": 1, "model": "llava:latest", "digest": "sha256:" + "d" * 64}),
    )
    calls = []

    def recognize(image, **kwargs):
        calls.append("ocr")
        return _ocr_lines()

    def inspect(png, profile):
        calls.append("visual")
        return [
            {
                "finding_id": "contrast-1",
                "category": "contrast",
                "severity": "minor",
                "confidence": 0.7,
                "explanation": "Low title contrast",
                "suggested_action": "REVIEW_STYLE",
                "region": {"x": 0.1, "y": 0.1, "width": 0.3, "height": 0.2},
            }
        ]

    monkeypatch.setattr(ocr_runs, "recognize", recognize)
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)
    monkeypatch.setattr(visual_runs, "inspect_approved_png", inspect)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        ocr = client.post(_url(doc), json=payload, headers=_headers())
        assert ocr.status_code == 201, ocr.text
        assert ocr.json()["status"] == "EXECUTED"
        visual_payload = {**payload, "operation_id": "vlm_" + uuid.uuid4().hex}
        visual_url = f"/api/designs/{doc}/revisions/1/visual-runs"
        visual = client.post(visual_url, json=visual_payload, headers=_headers())
        assert visual.status_code == 201, visual.text
        assert visual.json()["status"] == "EXECUTED"
        endpoint = visual_url + "/" + visual_payload["operation_id"] + "/unified-repair"
        params = {"ocr_operation_id": payload["operation_id"]}
        response = client.get(endpoint, params=params, headers=_headers())
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["next_action"] == "REVIEW_OCR_FIRST"
        assert report["proposal"] is None
        assert report["visual_observations"][0]["explanation"] == "Low title contrast"
        evidence = report["evidence"]
        assert evidence["ocr_model_profile_sha256"] == ocr.json()["model_profile_sha256"]
        assert evidence["visual_model_profile_sha256"] == visual.json()["model_profile_sha256"]
        assert report["quality_verified"] is False
        assert calls == ["ocr", "visual"]

        discovery = f"/api/designs/{doc}/revisions/1/inspection-runs"
        assert client.get(discovery, params={"kind": "ocr"}).status_code == 401
        forbidden = client.get(discovery, params={"kind": "ocr"}, headers=_headers(APPROVER))
        assert forbidden.status_code == 403
        for kind, expected in (("ocr", ocr.json()), ("visual", visual.json())):
            page = client.get(discovery, params={"kind": kind}, headers=_headers())
            assert page.status_code == 200, page.text
            result = page.json()
            assert result["document_id"] == doc
            assert result["revision"] == 1
            assert result["kind"] == kind
            assert result["next_cursor"] is None
            assert len(result["runs"]) == 1
            run = result["runs"][0]
            assert run["operation_id"] == expected["operation_id"]
            assert run["status"] == "EXECUTED"
            assert run["png_sha256"] == expected["png_sha256"]
            assert run["svg_sha256"] == expected["svg_sha256"]
            assert run["model_profile_sha256"] == expected["model_profile_sha256"]
            assert "findings" not in run and "observations" not in run
            assert "principal_id" not in run and "policy_digest" not in run
        invalid_kind = client.get(discovery, params={"kind": "other"}, headers=_headers())
        assert invalid_kind.status_code == 422
        missing = client.get(
            discovery.replace("/1/", "/99/"), params={"kind": "ocr"}, headers=_headers()
        )
        assert missing.status_code == 404
        assert calls == ["ocr", "visual"]

    with TestClient(app) as restarted:
        replay = restarted.get(endpoint, params=params, headers=_headers())
        assert replay.status_code == 200, replay.text
        assert replay.json() == report
        page = restarted.get(discovery, params={"kind": "ocr"}, headers=_headers())
        assert page.status_code == 200
        assert page.json()["runs"][0]["operation_id"] == payload["operation_id"]
        assert calls == ["ocr", "visual"]
        second_payload = {**visual_payload, "operation_id": "vlm_" + uuid.uuid4().hex}
        second = restarted.post(visual_url, json=second_payload, headers=_headers())
        assert second.status_code == 201, second.text
        ordered = sorted([visual_payload["operation_id"], second_payload["operation_id"]])
        page = restarted.get(
            discovery, params={"kind": "visual", "limit": 1}, headers=_headers()
        ).json()
        assert [row["operation_id"] for row in page["runs"]] == ordered[:1]
        assert page["next_cursor"] == ordered[0]
        tail = restarted.get(
            discovery,
            params={"kind": "visual", "limit": 1, "after": page["next_cursor"]},
            headers=_headers(),
        ).json()
        assert [row["operation_id"] for row in tail["runs"]] == ordered[1:]
        assert tail["next_cursor"] is None
        wrong_cursor = restarted.get(
            discovery, params={"kind": "ocr", "after": ordered[0]}, headers=_headers()
        )
        assert wrong_cursor.status_code == 422
        assert calls == ["ocr", "visual", "visual"]


def test_masked_candidate_execution_is_durable_and_never_updates_design(
    ocr_paths, product_bytes, monkeypatch
):
    from app.designs import background_candidates
    from app.masked_repair import MaskedRepairResult

    monkeypatch.setenv("POSTER_DESIGN_MASKED_REPAIR_ENABLED", "1")
    other_token = "ocr-other-exporter-" + "C" * 48
    policy = json.loads(os.environ["POSTER_DESIGN_REVIEWERS_JSON"])
    policy["other-exporter"] = {
        "token_sha256": hashlib.sha256(other_token.encode()).hexdigest(),
        "scopes": ["export"],
    }
    monkeypatch.setenv("POSTER_DESIGN_REVIEWERS_JSON", json.dumps(policy))

    def convert(svg, width, height):
        image = Image.new("RGB" if b"data-page-background" in svg else "RGBA", (width, height))
        if image.mode == "RGBA":
            image.putpixel((100, 100), (0, 0, 0, 128))
        stream = BytesIO()
        image.save(stream, format="PNG")
        return stream.getvalue(), "test-raster/1"

    calls = []

    def execute(client, model, source, mask, prompt):
        from app.mask_composite import compose_masked_candidate, read_binary_mask

        calls.append(prompt)
        with Image.open(BytesIO(source)) as raster:
            rgb = raster.convert("RGB")
        binary = read_binary_mask(mask, rgb.size)
        image = compose_masked_candidate(rgb, Image.new("RGB", rgb.size, "white"), binary)
        return MaskedRepairResult(
            image,
            hashlib.sha256(source).hexdigest(),
            hashlib.sha256(mask).hexdigest(),
            binary.histogram()[255],
        )

    monkeypatch.setattr(rasterization, "_convert_svg_to_png", convert)
    monkeypatch.setattr(background_candidates, "execute_masked_repair", execute)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        root = f"/api/designs/{doc}/revisions/1"
        params = {key: payload[key] for key in ("svg_sha256", "png_sha256")}
        mask = client.get(root + "/background-mask.png", params=params, headers=_headers())
        assert mask.status_code == 200, mask.text
        command = {
            **params,
            "operation_id": "mask_" + uuid.uuid4().hex,
            "mask_sha256": mask.headers["x-mask-sha256"],
            "prompt": "Improve background lighting",
        }
        endpoint = root + "/background-candidates"
        empty = client.get(endpoint, headers=_headers())
        assert empty.status_code == 200, empty.text
        assert empty.json() == {
            "schema_version": 1,
            "document_id": doc,
            "revision": 1,
            "candidates": [],
            "next_cursor": None,
        }
        assert client.get(endpoint, headers=_headers(APPROVER)).status_code == 403
        assert client.get(endpoint).status_code == 401
        assert client.get(endpoint, params={"limit": 9}, headers=_headers()).status_code == 422
        assert (
            client.get(endpoint, params={"after": "invalid"}, headers=_headers()).status_code == 422
        )
        missing = client.get(
            f"/api/designs/{doc}/revisions/2/background-candidates", headers=_headers()
        )
        assert missing.status_code == 404
        wrong = client.post(endpoint, json={**command, "mask_sha256": "0" * 64}, headers=_headers())
        assert wrong.status_code == 409
        forbidden = client.post(endpoint, json=command, headers=_headers(APPROVER))
        assert forbidden.status_code == 403
        assert calls == []
        created = client.post(endpoint, json=command, headers=_headers())
        assert created.status_code == 201, created.text
        result = created.json()
        assert result["status"] == "EXECUTED"
        assert result["release_ready"] is False
        assert result["quality_verified"] is False
        assert result["repair_authorized"] is False
        replay = client.post(endpoint, json=command, headers=_headers())
        assert replay.status_code == 200
        assert replay.json()["replayed"] is True
        conflict = client.post(
            endpoint, json={**command, "prompt": "Different edit"}, headers=_headers()
        )
        assert conflict.status_code == 409
        assert client.get(f"/api/designs/{doc}").json()["document"]["revision"] == 1
        assert calls == [command["prompt"]]
    with TestClient(app) as restarted:
        image_url = endpoint + "/" + command["operation_id"] + "/candidate.png"
        candidate = restarted.get(image_url, headers=_headers())
        assert candidate.status_code == 200, candidate.text
        assert hashlib.sha256(candidate.content).hexdigest() == result["candidate_sha256"]
        with Image.open(BytesIO(candidate.content)) as image:
            assert image.getpixel((100, 100)) == (0, 0, 0)
            assert image.getpixel((500, 500)) == (255, 255, 255)
        assert calls == [command["prompt"]]
        other = restarted.get(endpoint, headers=_headers(other_token))
        assert other.status_code == 200, other.text
        assert other.json()["candidates"] == []

        second_command = {**command, "operation_id": "mask_" + uuid.uuid4().hex}
        second = restarted.post(endpoint, json=second_command, headers=_headers())
        assert second.status_code == 201, second.text
        ordered = sorted([command["operation_id"], second_command["operation_id"]])
        page = restarted.get(endpoint, params={"limit": 1}, headers=_headers())
        assert page.status_code == 200, page.text
        assert page.headers["cache-control"] == "no-store"
        data = page.json()
        assert [row["operation_id"] for row in data["candidates"]] == ordered[:1]
        assert data["next_cursor"] == ordered[0]
        row = data["candidates"][0]
        assert row["status"] == "EXECUTED"
        assert row["requires_human_review"] is True
        assert row["release_ready"] is False
        assert "candidate_png" not in row
        assert "principal_id" not in row
        assert "policy_digest" not in row
        assert "request_fingerprint" not in row
        tail = restarted.get(
            endpoint, params={"limit": 1, "after": data["next_cursor"]}, headers=_headers()
        )
        assert tail.status_code == 200, tail.text
        assert [row["operation_id"] for row in tail.json()["candidates"]] == ordered[1:]
        assert tail.json()["next_cursor"] is None
        assert calls == [command["prompt"], command["prompt"]]

        # Collection discovery is metadata-only: it must not imply that the
        # stored candidate PNG still matches its digest.
        with sqlite3.connect(ocr_paths) as db:
            db.execute(
                "UPDATE design_background_candidates SET candidate_png = ? WHERE operation_id = ?",
                (b"corrupted candidate", command["operation_id"]),
            )
        discovered = restarted.get(endpoint, headers=_headers())
        assert discovered.status_code == 200
        assert len(discovered.json()["candidates"]) == 2
        corrupt = restarted.get(image_url, headers=_headers())
        assert corrupt.status_code == 503
        assert corrupt.json()["error"]["code"] == "DESIGN_STORAGE_UNAVAILABLE"
        assert calls == [command["prompt"], command["prompt"]]

    # The same principal with a changed policy cannot discover or download
    # candidates admitted under the previous policy digest.
    rotated_policy = json.loads(os.environ["POSTER_DESIGN_REVIEWERS_JSON"])
    rotated_policy["exporter"]["scopes"].append("audit.read")
    monkeypatch.setenv("POSTER_DESIGN_REVIEWERS_JSON", json.dumps(rotated_policy))
    with TestClient(app) as rotated:
        page = rotated.get(endpoint, headers=_headers())
        assert page.status_code == 200, page.text
        assert page.json()["candidates"] == []
        assert rotated.get(image_url, headers=_headers()).status_code == 404
        assert calls == [command["prompt"], command["prompt"]]


def test_background_apply_http_persists_new_unapproved_revision(
    ocr_paths, product_bytes, monkeypatch
):
    """Real app, journal, SQLite transaction and asset files; no model inference."""
    import base64
    from xml.etree import ElementTree

    from app.designs import background_candidates
    from app.mask_composite import compose_masked_candidate, read_binary_mask
    from app.masked_repair import MaskedRepairResult

    monkeypatch.setenv("POSTER_DESIGN_MASKED_REPAIR_ENABLED", "1")
    monkeypatch.setenv("POSTER_DESIGN_BACKGROUND_APPLY_ENABLED", "1")
    policy = json.loads(os.environ["POSTER_DESIGN_REVIEWERS_JSON"])
    policy["exporter"]["scopes"].append("repair.apply")
    monkeypatch.setenv("POSTER_DESIGN_REVIEWERS_JSON", json.dumps(policy))

    # A deterministic raster adapter exercises the real mask and preview
    # algorithms, including reading the new embedded background asset.
    # Real CairoSVG parity is tested separately in test_background_preview.
    def convert(svg, width, height):
        root = ElementTree.fromstring(svg)
        ns = "{http://www.w3.org/2000/svg}"
        page = next((n for n in root if n.get("data-page-background") == "true"), None)
        groups = [n for n in root if n.tag == ns + "g"]
        foreground = any(n.get("data-role") != "background" for n in groups)
        image = Image.new("RGBA", (width, height))
        if page is not None:
            image = Image.new("RGB", (width, height), page.get("fill"))
            for group in groups:
                if group.get("data-role") == "background":
                    embedded = group.find(ns + "image")
                    href = embedded.get("href") or embedded.get(
                        "{http://www.w3.org/1999/xlink}href"
                    )
                    assert href.startswith("data:image/png;base64,")
                    with Image.open(BytesIO(base64.b64decode(href.split(",", 1)[1]))) as bg:
                        image = bg.convert("RGB")
        if foreground:
            image.putpixel((100, 100), (0, 0, 0) if image.mode == "RGB" else (0, 0, 0, 255))
        stream = BytesIO()
        image.save(stream, format="PNG")
        return stream.getvalue(), "application-fixture/1"

    calls = []

    def execute(client, model, source, mask, prompt):
        calls.append(prompt)
        with Image.open(BytesIO(source)) as raster:
            rgb = raster.convert("RGB")
        binary = read_binary_mask(mask, rgb.size)
        image = compose_masked_candidate(rgb, Image.new("RGB", rgb.size, "white"), binary)
        return MaskedRepairResult(
            image,
            hashlib.sha256(source).hexdigest(),
            hashlib.sha256(mask).hexdigest(),
            binary.histogram()[255],
        )

    monkeypatch.setattr(rasterization, "_convert_svg_to_png", convert)
    monkeypatch.setattr(background_candidates, "execute_masked_repair", execute)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        root = f"/api/designs/{doc}/revisions/1"
        original = client.get(f"/api/designs/{doc}").json()["document"]
        params = {key: payload[key] for key in ("svg_sha256", "png_sha256")}
        mask = client.get(root + "/background-mask.png", params=params, headers=_headers())
        assert mask.status_code == 200, mask.text
        operation = "mask_" + uuid.uuid4().hex
        created = client.post(
            root + "/background-candidates",
            json={
                **params,
                "operation_id": operation,
                "mask_sha256": mask.headers["x-mask-sha256"],
                "prompt": "Improve background lighting",
            },
            headers=_headers(),
        )
        assert created.status_code == 201, created.text
        candidate = created.json()
        assert candidate["status"] == "EXECUTED"
        endpoint = root + "/background-candidates/" + operation + "/apply"
        body = {"candidate_sha256": candidate["candidate_sha256"], "confirm": True}
        assert client.post(endpoint, json=body, headers=_headers(APPROVER)).status_code == 403
        assert client.get(f"/api/designs/{doc}").json()["document"] == original
        applied = client.post(endpoint, json=body, headers=_headers())
        assert applied.status_code == 201, applied.text
        result = applied.json()
        assert result["document"]["revision"] == 2
        assert result["document"]["nodes"][0]["role"] == "background"
        assert result["document"]["nodes"][1:] == original["nodes"]
        assert result["command_id"] == "apply_" + operation
        assert result["release_ready"] is False
        assert result["quality_verified"] is False
        assert result["replayed"] is False
        assert client.get(f"/api/designs/{doc}/approval-target").json()["approved"] is False
        assert (
            client.get(
                f"/api/designs/{doc}/revisions/2/approved.png", headers=_headers()
            ).status_code
            == 409
        )
        assert calls == ["Improve background lighting"]

    with TestClient(app) as restarted:
        replay = restarted.post(endpoint, json=body, headers=_headers())
        assert replay.status_code == 200, replay.text
        assert replay.json() == {**result, "replayed": True}
        assert restarted.get(f"/api/designs/{doc}").json()["document"] == result["document"]
        assert calls == ["Improve background lighting"]
    with sqlite3.connect(ocr_paths) as db:
        assert db.execute("SELECT COUNT(*) FROM revisions").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM commands").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM design_approvals").fetchone()[0] == 1
