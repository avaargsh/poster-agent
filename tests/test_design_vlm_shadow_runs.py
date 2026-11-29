"""Explicit local VLM execution never overrides the design/approval/repair gate."""

import hashlib
import json
import sqlite3
import uuid
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import app.designs.rasterization as rasterization
import app.designs.visual_runs as visual_runs
from app.designs.vlm_local import VLMExecutionMetrics, VLMInspectionResult
from app.main import app

APPROVER = "vlm-approver-" + "A" * 48
EXPORTER = "vlm-exporter-" + "B" * 48
MODEL_DIGEST = "sha256:" + "d" * 64


@pytest.fixture
def local_vlm(tmp_path, monkeypatch):
    monkeypatch.setenv("POSTER_DATA_DIR", str(tmp_path / "posters"))
    monkeypatch.setenv("POSTER_EXECUTION_DB", str(tmp_path / "executions.sqlite3"))
    monkeypatch.setenv("POSTER_CHECKPOINT_DB", str(tmp_path / "checkpoints.sqlite3"))
    monkeypatch.setenv("POSTER_DESIGN_DB", str(tmp_path / "designs.sqlite3"))
    monkeypatch.setenv("POSTER_DESIGN_ASSET_DIR", str(tmp_path / "design-assets"))
    monkeypatch.setenv("POSTER_DESIGN_VLM_RUNS_ENABLED", "1")
    monkeypatch.setenv(
        "POSTER_DESIGN_VLM_MODEL_CONFIG_JSON",
        json.dumps({"schema_version": 1, "model": "llava:latest", "digest": MODEL_DIGEST}),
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
    with BytesIO() as buffer:
        Image.new("RGB", (1024, 1024), (20, 30, 40)).save(buffer, "PNG")
        image_bytes = buffer.getvalue()
    monkeypatch.setattr(
        rasterization,
        "_convert_svg_to_png",
        lambda svg, width, height: (image_bytes, "test-raster/1"),
    )
    return tmp_path / "designs.sqlite3"


def _headers(token=EXPORTER):
    return {"Authorization": f"Bearer {token}"}


def _prepare(client, product_bytes):
    created = client.post(
        "/api/designs",
        data={"title": "双十一牙刷", "price": "199.90", "cta": "立即抢购"},
        files={"product": ("product.png", product_bytes, "image/png")},
    )
    assert created.status_code == 201, created.text
    doc = created.json()["document"]["document_id"]
    target = client.get(f"/api/designs/{doc}/approval-target").json()
    approved = client.post(
        f"/api/designs/{doc}/approvals",
        json={
            "approval_id": "vlm-approval-" + uuid.uuid4().hex,
            "expected_revision": 1,
            "spec_digest": target["spec_digest"],
            "asset_manifest_digest": target["asset_manifest_digest"],
        },
        headers=_headers(APPROVER),
    )
    assert approved.status_code == 201, approved.text
    raster = client.get(f"/api/designs/{doc}/revisions/1/approved.png", headers=_headers())
    assert raster.status_code == 200, raster.text
    return doc, {
        "operation_id": "vlm_" + uuid.uuid4().hex,
        "svg_sha256": raster.headers["x-approved-svg-sha256"],
        "png_sha256": raster.headers["x-raster-png-sha256"],
    }


def _url(doc):
    return f"/api/designs/{doc}/revisions/1/visual-runs"


def _findings():
    return [
        {
            "finding_id": "contrast-1",
            "category": "contrast",
            "severity": "minor",
            "confidence": 0.7,
            "explanation": "标题与背景对比度不足",
            "suggested_action": "REVIEW_STYLE",
            "region": {"x": 0.1, "y": 0.1, "width": 0.3, "height": 0.2},
        }
    ]


def test_shadow_run_is_journaled_exact_once_and_never_grants_release(
    local_vlm, product_bytes, monkeypatch
):
    calls = []
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)

    def fake_inspect(png, profile):
        calls.append((png, profile.model))
        return _findings()

    monkeypatch.setattr(visual_runs, "inspect_approved_png", fake_inspect)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        reply = client.post(_url(doc), json=payload, headers=_headers())
        assert reply.status_code == 201, reply.text
        report = reply.json()
        assert report["status"] == "EXECUTED"
        assert report["principal_id"] == "exporter"
        assert report["model_name"] == "llava:latest"
        assert len(report["model_profile_sha256"]) == 64
        assert report["findings"] == _findings()
        assert report["replayed"] is False
        assert report["model_execution_attested"] is False
        assert report["quality_verified"] is False
        assert report["repair_authorized"] is False
        assert report["release_ready"] is False
        assert len(calls) == 1
        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200
        assert replay.json()["replayed"] is True
        assert len(calls) == 1
        changed = client.post(
            _url(doc), json={**payload, "png_sha256": "f" * 64}, headers=_headers()
        )
        assert changed.status_code == 409
        assert changed.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        assert len(calls) == 1
        found = client.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert found.status_code == 200
        assert found.json()["status"] == "EXECUTED"
        assert client.get(f"/api/designs/{doc}").json()["document"]["revision"] == 1

    with TestClient(app) as restarted:
        result = restarted.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert result.status_code == 200
        assert result.json()["status"] == "EXECUTED"
        assert len(calls) == 1


def test_shadow_run_persists_provider_and_client_execution_metrics(
    local_vlm, product_bytes, monkeypatch
):
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)
    metrics = VLMExecutionMetrics(
        client_elapsed_ms=123,
        provider_total_duration_ns=1_000_000,
        provider_load_duration_ns=200_000,
        provider_prompt_eval_count=120,
        provider_prompt_eval_duration_ns=300_000,
        provider_eval_count=18,
        provider_eval_duration_ns=400_000,
    )
    inspection = VLMInspectionResult(findings=_findings(), metrics=metrics)
    monkeypatch.setattr(visual_runs, "inspect_approved_png", lambda png, profile: inspection)

    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        created = client.post(_url(doc), json=payload, headers=_headers())
        assert created.status_code == 201, created.text
        expected = metrics.model_dump(mode="json")
        assert created.json()["runtime"]["execution_metrics"] == expected

        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200, replay.text
        assert replay.json()["runtime"]["execution_metrics"] == expected


def test_corrupt_persisted_execution_metrics_fail_closed_on_status_and_replay(
    local_vlm, product_bytes, monkeypatch
):
    calls = []
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)
    metrics = VLMExecutionMetrics(client_elapsed_ms=12)
    inspection = VLMInspectionResult(findings=_findings(), metrics=metrics)

    def fake_inspect(png, profile):
        calls.append(1)
        return inspection

    monkeypatch.setattr(visual_runs, "inspect_approved_png", fake_inspect)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        created = client.post(_url(doc), json=payload, headers=_headers())
        assert created.status_code == 201, created.text
        assert len(calls) == 1

        with sqlite3.connect(local_vlm) as db:
            row = db.execute(
                "SELECT runtime_json FROM design_vlm_runs WHERE operation_id = ?",
                (payload["operation_id"],),
            ).fetchone()
            runtime = json.loads(row[0])
            runtime["execution_metrics"]["client_elapsed_ms"] = True
            db.execute(
                "UPDATE design_vlm_runs SET runtime_json = ? WHERE operation_id = ?",
                (json.dumps(runtime), payload["operation_id"]),
            )

        lookup = client.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert lookup.status_code == 409, lookup.text
        assert lookup.json()["error"]["code"] == "VLM_JOURNAL_CORRUPT"

        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 409, replay.text
        assert replay.json()["error"]["code"] == "VLM_JOURNAL_CORRUPT"
        assert len(calls) == 1


def test_default_disabled_named_exporter_and_validated_source(
    local_vlm, product_bytes, monkeypatch
):
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)
    calls = []
    monkeypatch.setattr(
        visual_runs, "inspect_approved_png", lambda png, profile: calls.append(1) or []
    )
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        url = _url(doc)
        assert client.post(url, json=payload).status_code == 401
        assert client.post(url, json=payload, headers=_headers(APPROVER)).status_code == 403
        wrong = client.post(url, json={**payload, "svg_sha256": "f" * 64}, headers=_headers())
        assert wrong.status_code == 409
        assert wrong.json()["error"]["code"] == "VISUAL_SOURCE_MISMATCH"
        assert calls == []
        changed = client.post(
            f"/api/designs/{doc}/commands",
            json={
                "command_id": "vlm-stale-revision-0001",
                "actor": "user",
                "expected_revision": 1,
                "operations": [{"op": "set_text", "node_id": "title", "text": "新标题"}],
            },
        )
        assert changed.status_code == 200
        stale = client.post(url, json=payload, headers=_headers())
        assert stale.status_code == 409
        assert calls == []

    monkeypatch.setenv("POSTER_DESIGN_VLM_RUNS_ENABLED", "0")
    with TestClient(app) as disabled:
        denied = disabled.post(url, json=payload, headers=_headers())
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "VLM_EXECUTION_DISABLED"


def test_unknown_on_provider_or_source_ambiguity_no_reinvocation(
    local_vlm, product_bytes, monkeypatch
):
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)
    called = []

    def ambiguous(png, profile):
        called.append(1)
        raise RuntimeError("reply may have been lost")

    monkeypatch.setattr(visual_runs, "inspect_approved_png", ambiguous)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        response = client.post(_url(doc), json=payload, headers=_headers())
        assert response.status_code == 201, response.text
        assert response.json()["status"] == "UNKNOWN"
        assert response.json()["findings"] == []
        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200
        assert replay.json()["status"] == "UNKNOWN"
        assert len(called) == 1


def test_abandoned_executing_journal_recovers_unknown_without_retry(
    local_vlm, product_bytes, monkeypatch
):
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)
    monkeypatch.setattr(visual_runs, "inspect_approved_png", lambda png, profile: [])
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        completed = client.post(_url(doc), json=payload, headers=_headers())
        assert completed.status_code == 201
        with sqlite3.connect(local_vlm) as connection:
            connection.execute(
                "UPDATE design_vlm_runs SET status = 'EXECUTING', findings_json = NULL,"
                " finished_at = NULL WHERE operation_id = ?",
                (payload["operation_id"],),
            )
    with TestClient(app) as restarted:
        recovered = restarted.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert recovered.status_code == 200
        assert recovered.json()["status"] == "UNKNOWN"
        assert recovered.json()["reason"] == "RECOVERED_AFTER_RESTART"


def test_inflight_revision_change_quarantines_results(local_vlm, product_bytes, monkeypatch):
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)

        def race(png, profile):
            changed = client.post(
                f"/api/designs/{doc}/commands",
                json={
                    "command_id": "vlm-inference-race-0001",
                    "actor": "user",
                    "expected_revision": 1,
                    "operations": [{"op": "set_text", "node_id": "title", "text": "并发修改"}],
                },
            )
            assert changed.status_code == 200
            return _findings()

        monkeypatch.setattr(visual_runs, "inspect_approved_png", race)
        result = client.post(_url(doc), json=payload, headers=_headers())
        assert result.status_code == 201, result.text
        assert result.json()["status"] == "UNKNOWN"
        assert result.json()["reason"] == "SOURCE_CHANGED"
        assert result.json()["findings"] == []


def test_config_requires_exact_local_digest_and_unsafe_model_output_fails_closed():
    from app.designs.vlm_local import VLMModelProfileError, load_vlm_profile, parse_findings

    cfg = {"schema_version": 1, "model": "llava:latest", "digest": MODEL_DIGEST}
    profile = load_vlm_profile(json.dumps(cfg))
    assert profile.model == "llava:latest"
    assert len(profile.fingerprint) == 64
    for invalid in (
        None,
        "{}",
        json.dumps({**cfg, "endpoint": "https://example.com"}),
        json.dumps({**cfg, "digest": "f" * 64}),
        json.dumps({**cfg, "model": "llava/../../etc"}),
        json.dumps({**cfg, "schema_version": True}),
    ):
        with pytest.raises(VLMModelProfileError):
            load_vlm_profile(invalid)
    assert parse_findings(json.dumps({"findings": _findings()})) == _findings()
    for invalid in (
        '{"findings":[], "release_ready":true}',
        '{"findings":[{"category":"price"}]}',
        '{"findings":[]}' + " " * 34000,
        '{"findings":[{"finding_id":"a","category":"contrast","severity":"minor",'
        '"confidence":1,"explanation":"good\\nnot allowed"}]}',
    ):
        with pytest.raises(ValueError):
            parse_findings(invalid)


@pytest.mark.parametrize(
    "mutation",
    [
        "malformed_findings",
        "wrong_findings_shape",
        "injected_release_authority",
        "oversized_findings",
        "deeply_nested_findings",
        "malformed_runtime",
        "deeply_nested_runtime",
        "spoofed_runtime_attestation",
        "mismatched_runtime_model_digest",
        "unknown_with_stale_findings",
    ],
)
def test_corrupted_vlm_journal_fails_closed_on_status_and_replay(
    local_vlm, product_bytes, monkeypatch, mutation
):
    calls = []
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)

    def inspect(png, profile):
        calls.append(1)
        return _findings()

    monkeypatch.setattr(visual_runs, "inspect_approved_png", inspect)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        created = client.post(_url(doc), json=payload, headers=_headers())
        assert created.status_code == 201, created.text
        assert created.json()["status"] == "EXECUTED"
        assert len(calls) == 1

        with sqlite3.connect(local_vlm) as db:
            if mutation == "malformed_findings":
                changes = {"findings_json": "{broken"}
            elif mutation == "wrong_findings_shape":
                changes = {"findings_json": "{}"}
            elif mutation == "injected_release_authority":
                changes = {
                    "findings_json": json.dumps(
                        [{**_findings()[0], "release_ready": True}], ensure_ascii=False
                    )
                }
            elif mutation == "oversized_findings":
                changes = {"findings_json": "[" + " " * 33000 + "]"}
            elif mutation == "deeply_nested_findings":
                changes = {"findings_json": "[" * 10000 + "0" + "]" * 10000}
            elif mutation == "malformed_runtime":
                changes = {"runtime_json": "{broken"}
            elif mutation == "deeply_nested_runtime":
                changes = {"runtime_json": "[" * 1500 + "0" + "]" * 1500}
            elif mutation == "spoofed_runtime_attestation":
                changes = {
                    "runtime_json": json.dumps(
                        {
                            "source": "local_ollama",
                            "local_model_digest_claim": MODEL_DIGEST,
                            "execution_evidence": "OPERATOR_LOCAL_NOT_ATTESTED",
                            "attested": True,
                        }
                    )
                }
            elif mutation == "mismatched_runtime_model_digest":
                changes = {
                    "runtime_json": json.dumps(
                        {
                            "source": "local_ollama",
                            "local_model_digest_claim": "sha256:" + "a" * 64,
                            "execution_evidence": "OPERATOR_LOCAL_NOT_ATTESTED",
                            "attested": False,
                        }
                    )
                }
            else:
                changes = {"status": "UNKNOWN"}
            for column, value in changes.items():
                db.execute(
                    f"UPDATE design_vlm_runs SET {column} = ? WHERE operation_id = ?",
                    (value, payload["operation_id"]),
                )

        lookup = client.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert lookup.status_code == 409, lookup.text
        assert lookup.json()["error"]["code"] == "VLM_JOURNAL_CORRUPT"

        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 409, replay.text
        assert replay.json()["error"]["code"] == "VLM_JOURNAL_CORRUPT"
        assert len(calls) == 1


@pytest.mark.parametrize("mutation", ["png_bytes", "rasterizer", "raster_unavailable"])
def test_postflight_raster_drift_quarantines_local_shadow_result(
    local_vlm, product_bytes, monkeypatch, mutation
):
    """Exact approved pixels and rasterizer must survive the model call."""
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)
    calls = []
    original_converter = rasterization._convert_svg_to_png

    def changed_converter(svg, width, height):
        png, engine = original_converter(svg, width, height)
        if mutation == "raster_unavailable":
            raise rasterization.RasterUnavailable("postflight renderer unavailable")
        if mutation == "rasterizer":
            return png, "test-raster/changed"
        with BytesIO() as buffer:
            Image.new("RGB", (width, height), (21, 31, 41)).save(buffer, "PNG")
            return buffer.getvalue(), engine

    def inspect(png, profile):
        calls.append(1)
        monkeypatch.setattr(rasterization, "_convert_svg_to_png", changed_converter)
        return _findings()

    monkeypatch.setattr(visual_runs, "inspect_approved_png", inspect)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        response = client.post(_url(doc), json=payload, headers=_headers())
        assert response.status_code == 201, response.text
        assert response.json()["status"] == "UNKNOWN"
        assert response.json()["reason"] == "SOURCE_CHANGED"
        assert response.json()["findings"] == []
        assert response.json()["runtime"] is None
        assert response.json()["release_ready"] is False

        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200, replay.text
        assert replay.json()["status"] == "UNKNOWN"
        assert len(calls) == 1


@pytest.mark.parametrize(
    "mutation",
    [
        "executed_empty_started_at",
        "executed_naive_started_at",
        "executed_missing_finished_at",
        "executed_non_monotonic_timestamps",
        "executed_with_failure_reason",
        "unknown_missing_reason",
        "unknown_missing_finished_at",
        "executing_with_stale_reason",
        "executing_with_stale_finished_at",
    ],
)
def test_vlm_journal_state_requires_consistent_terminal_metadata(
    local_vlm, product_bytes, monkeypatch, mutation
):
    """Persisted state labels cannot outlive their required journal metadata."""
    calls = []
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)
    monkeypatch.setattr(
        visual_runs, "inspect_approved_png", lambda png, profile: calls.append(1) or _findings()
    )
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        created = client.post(_url(doc), json=payload, headers=_headers())
        assert created.status_code == 201, created.text
        assert created.json()["status"] == "EXECUTED"
        assert len(calls) == 1

        changes = {
            "executed_empty_started_at": {"started_at": ""},
            "executed_naive_started_at": {"started_at": "2026-11-24T12:00:00"},
            "executed_missing_finished_at": {"finished_at": None},
            "executed_non_monotonic_timestamps": {
                "started_at": "2026-11-24T12:00:00+00:00",
                "finished_at": "2026-11-24T11:59:59+00:00",
            },
            "executed_with_failure_reason": {"reason": "VLM_EXECUTION_AMBIGUOUS"},
            "unknown_missing_reason": {
                "status": "UNKNOWN",
                "findings_json": None,
                "runtime_json": None,
                "reason": None,
            },
            "unknown_missing_finished_at": {
                "status": "UNKNOWN",
                "findings_json": None,
                "runtime_json": None,
                "reason": "VLM_EXECUTION_AMBIGUOUS",
                "finished_at": None,
            },
            "executing_with_stale_reason": {
                "status": "EXECUTING",
                "findings_json": None,
                "runtime_json": None,
                "reason": "VLM_EXECUTION_AMBIGUOUS",
                "finished_at": None,
            },
            "executing_with_stale_finished_at": {
                "status": "EXECUTING",
                "findings_json": None,
                "runtime_json": None,
                "reason": None,
                "finished_at": created.json()["finished_at"],
            },
        }[mutation]
        with sqlite3.connect(local_vlm) as db:
            assignments = ", ".join(f"{column} = ?" for column in changes)
            db.execute(
                f"UPDATE design_vlm_runs SET {assignments} WHERE operation_id = ?",
                (*changes.values(), payload["operation_id"]),
            )

        lookup = client.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert lookup.status_code == 409, lookup.text
        assert lookup.json()["error"]["code"] == "VLM_JOURNAL_CORRUPT"

        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 409, replay.text
        assert replay.json()["error"]["code"] == "VLM_JOURNAL_CORRUPT"
        assert len(calls) == 1


@pytest.mark.parametrize("changed_pixels", [False, True])
def test_journal_repair_plan_reuses_findings_without_another_model_call(
    local_vlm, product_bytes, monkeypatch, changed_pixels
):
    calls = []
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)
    findings = _findings()
    findings[0]["category"] = "text_legibility"
    monkeypatch.setattr(
        visual_runs, "inspect_approved_png", lambda png, profile: calls.append(1) or findings
    )
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        url = _url(doc) + "/" + payload["operation_id"] + "/repair-plan"
        assert client.get(url, headers=_headers()).status_code == 404
        run = client.post(_url(doc), json=payload, headers=_headers())
        assert run.status_code == 201, run.text
        assert client.get(url, headers=_headers(APPROVER)).status_code == 403
        reply = client.get(url, headers=_headers())
        assert reply.status_code == 200, reply.text
        plan = reply.json()
        assert plan["source_operation_id"] == payload["operation_id"]
        assert plan["proposal"]["expected_revision"] == 1
        assert plan["proposal"]["operations"][0]["node_id"] == "title"
        assert plan["repair_authorized"] is False
        assert client.get(url, headers=_headers()).json() == plan
        assert client.get(f"/api/designs/{doc}").json()["document"]["revision"] == 1
        sessions = f"/api/designs/{doc}/repair-sessions"
        session_id = "repair_" + uuid.uuid4().hex
        baseline = {"revision": 1, "operation_id": payload["operation_id"]}
        create_session = {"session_id": session_id, "baseline": baseline, "max_rounds": 1}
        assert client.post(sessions, json=create_session).status_code == 401
        opened = client.post(sessions, json=create_session, headers=_headers())
        assert opened.status_code == 201, opened.text
        assert opened.json()["version"] == 1
        assert opened.json()["state"] == "OPEN"
        assert opened.json()["remaining_rounds"] == 1
        assert client.get(sessions).status_code == 401
        assert client.get(sessions, headers=_headers(APPROVER)).status_code == 403
        second_id = "repair_" + ("0" * 32 if session_id[-32:] != "0" * 32 else "f" * 32)
        second = client.post(
            sessions, json={**create_session, "session_id": second_id}, headers=_headers()
        )
        assert second.status_code == 201, second.text
        page = client.get(sessions, params={"limit": 1}, headers=_headers()).json()
        ordered_ids = sorted([session_id, second_id])
        assert [item["session_id"] for item in page["sessions"]] == ordered_ids[:1]
        assert page["next_cursor"] == ordered_ids[0]
        other_page = client.get(
            sessions, params={"limit": 1, "after": page["next_cursor"]}, headers=_headers()
        ).json()
        assert [item["session_id"] for item in other_page["sessions"]] == ordered_ids[1:]
        assert other_page["next_cursor"] is None
        session_url = sessions + "/" + session_id
        assert client.get(session_url, headers=_headers(APPROVER)).status_code == 403
        assert client.post(sessions, json=create_session, headers=_headers()).status_code == 200
        changed_budget = {**create_session, "max_rounds": 2}
        assert client.post(sessions, json=changed_budget, headers=_headers()).status_code == 409
        created = client.post(f"/api/designs/{doc}/proposals", json=plan["proposal"])
        assert created.status_code == 201, created.text
        assert len(calls) == 1

        proposal = created.json()
        preview = client.get(proposal["preview_url"])
        assert preview.status_code == 200, preview.text
        applied = client.post(f"/api/designs/{doc}/proposals/{proposal['proposal_id']}/apply")
        assert applied.status_code == 200, applied.text
        updated = applied.json()["document"]
        assert updated["revision"] == 2
        title = next(node for node in updated["nodes"] if node["node_id"] == "title")
        assert title["font_size"] == plan["proposal"]["operations"][0]["font_size"]
        assert client.get(url, headers=_headers()).status_code == 409
        assert len(calls) == 1

        target = client.get(f"/api/designs/{doc}/approval-target").json()
        assert target["revision"] == 2
        approved = client.post(
            f"/api/designs/{doc}/approvals",
            json={
                "approval_id": "repair-reapproval-" + uuid.uuid4().hex,
                "expected_revision": 2,
                "spec_digest": target["spec_digest"],
                "asset_manifest_digest": target["asset_manifest_digest"],
            },
            headers=_headers(APPROVER),
        )
        assert approved.status_code == 201, approved.text
        if changed_pixels:
            with BytesIO() as buffer:
                Image.new("RGB", (1024, 1024), (50, 60, 70)).save(buffer, "PNG")
                updated_png = buffer.getvalue()
            monkeypatch.setattr(
                rasterization,
                "_convert_svg_to_png",
                lambda svg, width, height: (updated_png, "test-raster/1"),
            )
            findings.clear()
        raster = client.get(f"/api/designs/{doc}/revisions/2/approved.png", headers=_headers())
        assert raster.status_code == 200, raster.text
        assert raster.headers["x-approved-svg-sha256"] != payload["svg_sha256"]
        verified = client.post(
            f"/api/designs/{doc}/revisions/2/visual-runs",
            json={
                "operation_id": "vlm_" + uuid.uuid4().hex,
                "svg_sha256": raster.headers["x-approved-svg-sha256"],
                "png_sha256": raster.headers["x-raster-png-sha256"],
            },
            headers=_headers(),
        )
        assert verified.status_code == 201, verified.text
        assert verified.json()["revision"] == 2
        assert verified.json()["quality_verified"] is False
        comparison_url = (
            f"/api/designs/{doc}/revisions/2/visual-runs/"
            f"{verified.json()['operation_id']}/comparison"
        )
        params = {"before_revision": 1, "before_operation_id": payload["operation_id"]}
        assert client.get(comparison_url, params=params).status_code == 401
        comparison = client.get(comparison_url, params=params, headers=_headers())
        assert comparison.status_code == 200, comparison.text
        result = comparison.json()
        if changed_pixels:
            assert result["trend"] == "IMPROVED"
            assert result["next_action"] == "REVIEW_AND_STOP"
            assert result["reason"] is None
        else:
            assert result["trend"] == "INCOMPARABLE"
            assert result["reason"] == "SAME_RASTER"
            assert result["next_action"] == "MANUAL_REVIEW"
        assert result["quality_verified"] is False
        assert result["repair_authorized"] is False
        progress = client.post(
            f"/api/designs/{doc}/repair-progress-preview",
            json={
                "runs": [
                    {"revision": 1, "operation_id": payload["operation_id"]},
                    {"revision": 2, "operation_id": verified.json()["operation_id"]},
                ],
                "max_rounds": 1,
            },
            headers=_headers(),
        )
        assert progress.status_code == 200, progress.text
        assert progress.json()["observed_rounds"] == 1
        assert progress.json()["remaining_rounds"] == 0
        assert progress.json()["next_action"] == result["next_action"]
        assert progress.json()["repair_authorized"] is False
        append_url = session_url + "/runs"
        step = {
            "expected_version": 1,
            "run": {"revision": 2, "operation_id": verified.json()["operation_id"]},
        }
        assert client.get(session_url, headers=_headers()).json()["current_head"] is False
        appended = client.post(append_url, json=step, headers=_headers())
        assert appended.status_code == 200, appended.text
        session = appended.json()
        assert session["version"] == 2
        assert session["state"] == "REVIEW_REQUIRED"
        assert session["remaining_rounds"] == 0
        assert session["next_action"] == result["next_action"]
        assert session["repair_authorized"] is False
        assert client.post(append_url, json=step, headers=_headers()).json() == session
        assert (
            client.post(
                append_url, json={**step, "expected_version": 2}, headers=_headers()
            ).status_code
            == 409
        )
        assert len(calls) == 2

    with TestClient(app) as restarted:
        read = restarted.get(session_url, headers=_headers())
        assert read.status_code == 200, read.text
        assert read.json() == session
        page = restarted.get(sessions, headers=_headers()).json()
        entries = {item["session_id"]: item for item in page["sessions"]}
        assert entries[session_id]["version"] == 2
        assert entries[session_id]["current_head"] is True
        assert entries[second_id]["version"] == 1
        assert entries[second_id]["current_head"] is False
        assert len(calls) == 2


def test_journal_repair_plan_refuses_unknown_run(local_vlm, product_bytes, monkeypatch):
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)

    def ambiguous(png, profile):
        raise RuntimeError("unknown completion")

    monkeypatch.setattr(visual_runs, "inspect_approved_png", ambiguous)
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        run = client.post(_url(doc), json=payload, headers=_headers())
        assert run.json()["status"] == "UNKNOWN"
        url = _url(doc) + "/" + payload["operation_id"] + "/repair-plan"
        reply = client.get(url, headers=_headers())
        assert reply.status_code == 409, reply.text
        assert reply.json()["error"]["code"] == "VLM_RUN_NOT_EXECUTED"


def test_unified_repair_checks_same_raster_and_prioritizes_ocr(
    local_vlm, product_bytes, monkeypatch
):
    import app.designs.routes as routes

    calls = []
    findings = _findings()
    findings[0]["category"] = "text_legibility"
    monkeypatch.setattr(visual_runs, "verify_ollama_model", lambda profile: None)
    monkeypatch.setattr(
        visual_runs, "inspect_approved_png", lambda png, profile: calls.append(1) or findings
    )
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        created = client.post(_url(doc), json=payload, headers=_headers())
        assert created.status_code == 201, created.text
        visual = created.json()
        ocr_id = "ocr_" + uuid.uuid4().hex
        ocr = {
            key: visual[key]
            for key in (
                "document_id",
                "revision",
                "approval_id",
                "spec_digest",
                "asset_manifest_digest",
                "renderer_version",
                "svg_sha256",
                "png_sha256",
            )
        }
        ocr.update(
            operation_id=ocr_id,
            model_profile_sha256="c" * 64,
            comparison_fingerprint_sha256="a" * 64,
            design_node_overlap_fingerprint_sha256="b" * 64,
            field_checks=[{"field": "price", "status": "MISMATCH"}],
            design_node_overlap_checks=[
                {"field": "price", "status": "NO_VALID_OCR_BOX", "node_id": "price"}
            ],
        )
        monkeypatch.setattr(routes, "compare_journaled_ocr_run", lambda *a, **kw: dict(ocr))
        endpoint = _url(doc) + "/" + payload["operation_id"] + "/unified-repair"
        params = {"ocr_operation_id": ocr_id}
        assert client.get(endpoint, params=params).status_code == 401
        reply = client.get(endpoint, params=params, headers=_headers())
        assert reply.status_code == 200, reply.text
        report = reply.json()
        assert report["next_action"] == "REVIEW_OCR_FIRST"
        assert report["proposal"] is None
        assert report["ocr_tasks"][0]["protected_business_field"] is True
        assert report["ocr_operation_id"] == ocr_id
        assert report["visual_operation_id"] == payload["operation_id"]
        assert report["quality_verified"] is False
        assert client.get(f"/api/designs/{doc}").json()["document"]["revision"] == 1
        ocr["png_sha256"] = "f" * 64
        conflict = client.get(endpoint, params=params, headers=_headers())
        assert conflict.status_code == 409, conflict.text
        assert len(calls) == 1


def test_vllm_journal_records_operator_digest_and_replays_without_inference(
    local_vlm, product_bytes, monkeypatch
):
    monkeypatch.setenv(
        "POSTER_DESIGN_VLM_MODEL_CONFIG_JSON",
        json.dumps(
            {
                "schema_version": 2,
                "provider": "vllm",
                "model": "Qwen/Qwen2.5-VL-7B-Instruct",
                "deployment_digest": MODEL_DIGEST,
            }
        ),
    )
    calls = []
    monkeypatch.setattr(visual_runs, "verify_vllm_model", lambda profile: calls.append("verify"))
    monkeypatch.setattr(
        visual_runs,
        "inspect_approved_png",
        lambda png, profile: calls.append("inspect") or _findings(),
    )
    with TestClient(app) as client:
        doc, payload = _prepare(client, product_bytes)
        response = client.post(_url(doc), json=payload, headers=_headers())
        assert response.status_code == 201, response.text
        run = response.json()
        assert run["status"] == "EXECUTED"
        assert run["runtime"]["source"] == "local_vllm"
        assert run["runtime"]["operator_deployment_digest"] == MODEL_DIGEST
        assert "local_model_digest_claim" not in run["runtime"]
        assert run["model_execution_attested"] is False
        assert calls == ["verify", "inspect", "verify"]
        replay = client.post(_url(doc), json=payload, headers=_headers())
        assert replay.status_code == 200, replay.text
        assert replay.json()["replayed"] is True
    with TestClient(app) as restarted:
        result = restarted.get(_url(doc) + "/" + payload["operation_id"], headers=_headers())
        assert result.status_code == 200, result.text
        assert result.json() == run
        assert calls == ["verify", "inspect", "verify"]
