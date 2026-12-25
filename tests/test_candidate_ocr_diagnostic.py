"""V3 diagnostic route stays read-only and bound to the current native preview."""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

from test_design_branded_composite import brand_face as brand_face
from test_design_branded_composite import kit as kit
from test_design_branded_composite import profile as profile
from test_design_confirmed_candidate_http import configured as configured
from test_design_confirmed_candidate_http import confirmed_request as confirmed_request
from test_design_template_preview_api import local_client as local_client

from app.designs import candidate_ocr_diagnostic as diagnostic
from app.designs.commands import CommandBatch, SetText
from app.main import app


def test_current_native_ocr_diagnostic_guards_and_no_approval(confirmed_request, monkeypatch):
    client, db, _, url, request = confirmed_request
    confirmed = client.post(url, json=request)
    assert confirmed.status_code == 201
    document = confirmed.json()["document"]
    base = "/api/design-candidates/" + document["document_id"]
    raster = client.get(base + "/revisions/1/preview.png")
    query = {
        "binding_sha256": raster.headers["x-preview-binding-sha256"],
        "png_sha256": raster.headers["x-preview-png-sha256"],
    }
    endpoint = base + "/revisions/1/ocr-diagnostic"
    secret = "x" * 40
    monkeypatch.setattr(app.state, "design_ocr_runs_enabled", True)
    monkeypatch.setattr(
        app.state,
        "design_reviewer_policy_raw",
        json.dumps(
            {
                "reviewer": {
                    "token_sha256": hashlib.sha256(secret.encode()).hexdigest(),
                    "scopes": ["export"],
                }
            }
        ),
    )
    auth = {"Authorization": "Bearer " + secret}
    calls = []
    monkeypatch.setattr(
        diagnostic, "load_model_profile", lambda _: SimpleNamespace(fingerprint="a" * 64)
    )
    rows = []
    for field in ("title", "price", "cta"):
        node = next(n for n in document["nodes"] if n["role"] == field)
        text = "199.90" if field == "price" else "".join(line["text"] for line in node["lines"])
        x, y = int(node["x"]) + 1, int(node["y"]) + 1
        rows.append({"text": text, "score": 0.9, "bbox": [x, y, x + 1, y + 1]})

    def recognize(path, **_):
        calls.append(path.read_bytes())
        return rows

    rows.append({"text": "", "score": 0.0, "bbox": [0, 0, 1, 1]})
    monkeypatch.setattr(diagnostic, "_recognize_serialized", recognize)
    assert client.post(endpoint, params=query).status_code == 401
    assert (
        client.post(endpoint, params=query | {"png_sha256": "0" * 64}, headers=auth).status_code
        == 409
    )
    assert calls == []
    before = db.read_bytes()
    result = client.post(endpoint, params=query, headers=auth)
    assert result.status_code == 200, result.text
    report = result.json()
    assert calls == [raster.content]
    assert report["unrecognized_zero_confidence_boxes"] == [[0, 0, 1, 1]]
    assert len(report["observations"]) == 3
    assert all(item["status"] == "REGION_MATCH" for item in report["field_checks"])
    assert report["quality_verified"] is report["release_ready"] is report["journaled"] is False
    assert db.read_bytes() == before
    assert client.get("/api/designs/" + document["document_id"]).status_code == 404
    rows[0]["bbox"] = [0, 0, 1, 1]
    denied = client.post(endpoint, params=query, headers=auth).json()
    assert denied["field_checks"][0]["status"] == "REVIEW_REQUIRED"
    assert denied["release_ready"] is False

    rows[-1]["score"] = 0.5
    assert client.post(endpoint, params=query, headers=auth).status_code == 503

    rows[-1]["score"] = 0.0

    def recognize_then_edit(path, **kwargs):
        captured = recognize(path, **kwargs)
        title = next(n for n in document["nodes"] if n["role"] == "title")
        app.state.design_manager.apply_versioned_commands(
            document["document_id"],
            CommandBatch(
                command_id="during_ocr_edit",
                expected_revision=1,
                actor="user",
                operations=[SetText(op="set_text", node_id=title["node_id"], text="新品 XYZ")],
            ),
            profile=app.state.template_preview_font,
        )
        return captured

    monkeypatch.setattr(diagnostic, "_recognize_serialized", recognize_then_edit)
    stale = client.post(endpoint, params=query, headers=auth)
    assert stale.status_code == 409
    assert "observations" not in stale.json()
