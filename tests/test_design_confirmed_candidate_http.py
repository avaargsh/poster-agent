"""HTTP confirmation must preserve measured preview authority and isolation."""

from __future__ import annotations

import hashlib
import json
import sqlite3

import pytest
from test_design_brand_preview_api import _request
from test_design_brand_preview_api import configured as configured
from test_design_branded_composite import brand_face as brand_face
from test_design_branded_composite import kit as kit
from test_design_branded_composite import profile as profile
from test_design_template_preview_api import local_client as local_client

from app.designs.commands import CommandBatch, SetText


@pytest.fixture
def confirmed_request(configured, local_client, product_bytes):
    policy, _ = configured
    client, db, assets = local_client
    options = client.get("/api/design-templates/brand-preview").json()
    url, request = _request(client, product_bytes, policy, options)
    preview = client.post(url, json=request)
    assert preview.status_code == 200, preview.text[:200]
    assert not db.exists() and not assets.exists()
    request["expected_preview_sha256"] = preview.headers["x-preview-candidate-sha256"]
    return client, db, assets, url.replace("brand-preview.png", "confirm"), request


def test_confirmed_http_snapshot_is_isolated_from_legacy_designs(confirmed_request):
    client, db, _, url, request = confirmed_request
    response = client.post(url, json=request)
    assert response.status_code == 201, response.text[:300]
    payload = response.json()
    assert payload["candidate_status"] == "persisted_unapproved"
    assert payload["release_ready"] is False
    assert response.headers["cache-control"] == "no-store"
    document = payload["document"]
    assert document["schema_version"] == 3 and document["revision"] == 1
    base = "/api/design-candidates/" + document["document_id"]
    assert client.get(base).json() == payload
    assert client.get(base + "/revisions/1").json() == payload
    history = client.get(base + "/revisions?limit=1")
    assert history.status_code == 200
    assert history.json()["head_revision"] == 1
    assert history.json()["next_cursor"] is None
    assert [item["revision"] for item in history.json()["revisions"]] == [1]
    assert client.get("/api/designs/" + document["document_id"]).status_code == 404
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM designs").fetchone()[0] == 0
        assert (
            connection.execute("SELECT COUNT(*) FROM design_versioned_candidates").fetchone()[0]
            == 1
        )


@pytest.mark.parametrize("kind", ["receipt", "missing", "price", "font", "origin", "duplicate"])
def test_invalid_http_confirmation_never_initializes_design_storage(confirmed_request, kind):
    client, db, assets, url, request = confirmed_request
    headers = {}
    if kind == "receipt":
        request["expected_preview_sha256"] = "0" * 64
    elif kind == "missing":
        del request["expected_preview_sha256"]
    elif kind == "price":
        request["price"] = "201.00"
    elif kind == "font":
        request["font_fingerprint"] = "0" * 64
    elif kind == "origin":
        headers["origin"] = "https://example.com"

    if kind == "duplicate":
        body = json.dumps(request, ensure_ascii=False)
        duplicate = body.replace('"title":', '"title": "新品 XYZ", "title":', 1)
        assert duplicate != body and duplicate.count('"title":') == 2
        response = client.post(url, content=duplicate, headers={"content-type": "application/json"})
    else:
        response = client.post(url, json=request, headers=headers)
    assert response.status_code == {
        "missing": 422,
        "origin": 403,
        "duplicate": 422,
    }.get(kind, 409)
    assert not db.exists() and not assets.exists()


def test_confirm_replay_uses_one_durable_candidate(confirmed_request):
    client, db, _, url, request = confirmed_request
    first = client.post(url, json=request)
    second = client.post(url, json=request)
    assert first.status_code == second.status_code == 201
    assert second.json() == first.json()
    document_id = first.json()["document"]["document_id"]
    assert client.get("/api/design-candidates/" + document_id).json() == first.json()
    with sqlite3.connect(db) as connection:
        assert (
            connection.execute("SELECT COUNT(*) FROM design_versioned_candidates").fetchone()[0]
            == 1
        )
        count = connection.execute("SELECT COUNT(*) FROM design_versioned_candidate_previews")
        assert count.fetchone()[0] == 1


def test_history_reads_the_canonical_edited_revision_without_public_write(confirmed_request):
    client, _, _, url, request = confirmed_request
    response = client.post(url, json=request)
    assert response.status_code == 201, response.text
    original = response.json()
    document = original["document"]
    document_id = document["document_id"]
    title = next(node for node in document["nodes"] if node["role"] == "title")
    command = CommandBatch(
        command_id="http_history_01",
        expected_revision=1,
        actor="user",
        operations=[SetText(node_id=title["node_id"], text="新品 XYZ XYZ")],
    )
    state = client.app.state
    result = state.design_manager.apply_versioned_commands(
        document_id, command, profile=state.template_preview_font
    ).revision
    base = "/api/design-candidates/" + document_id
    current = client.get(base)
    assert current.status_code == 200
    assert current.json()["document"] == result.document.model_dump(mode="json")
    assert current.json()["release_ready"] is False
    assert client.get(base + "/revisions/1").json() == original
    first = client.get(base + "/revisions?limit=1").json()
    assert first["head_revision"] == 2
    assert first["next_cursor"] == 2
    assert first["revisions"][0]["binding_sha256"] == result.binding_sha256
    previous = client.get(base + "/revisions?cursor=2&limit=1").json()
    assert [item["revision"] for item in previous["revisions"]] == [1]
    assert previous["next_cursor"] is None
    assert client.get(base + "/revisions/3").status_code == 404
    assert client.post(url, json=request).json() == original
    assert client.get(base).json() == current.json()


def test_http_copy_edit_replay_conflict_and_restore(confirmed_request):
    client, db, _, url, request = confirmed_request
    original = client.post(url, json=request)
    assert original.status_code == 201, original.text
    root = original.json()["document"]
    base = "/api/design-candidates/" + root["document_id"]
    title = next(node for node in root["nodes"] if node["role"] == "title")
    command = {
        "command_id": "http_copy_001",
        "expected_revision": 1,
        "actor": "user",
        "operations": [{"op": "set_text", "node_id": title["node_id"], "text": "新品 XYZ XYZ"}],
    }
    edited = client.post(base + "/commands", json=command)
    assert edited.status_code == 200, edited.text
    result = edited.json()
    assert result["document"]["revision"] == 2
    assert result["replayed"] is False
    assert result["release_ready"] is False
    assert len(result["binding_sha256"]) == 64
    protected = [node for node in root["nodes"] if node["role"] != "title"]
    assert [node for node in result["document"]["nodes"] if node["role"] != "title"] == protected
    replay = client.post(base + "/commands", json=command)
    assert replay.status_code == 200
    assert replay.json() == result | {"replayed": True}
    changed = command | {
        "operations": [{"op": "set_text", "node_id": title["node_id"], "text": "新品 ABC"}]
    }
    conflict = client.post(base + "/commands", json=changed)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    stale = client.post(base + "/commands", json=command | {"command_id": "http_copy_002"})
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "REVISION_CONFLICT"
    restored = client.post(
        base + "/commands",
        json={
            "command_id": "http_restore_01",
            "expected_revision": 2,
            "actor": "user",
            "operations": [{"op": "restore_revision", "revision": 1}],
        },
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["document"] == root | {"revision": 3}
    assert restored.json()["restored_from"] == 1
    assert client.get(base + "/revisions/1").json() == original.json()
    assert client.get(base).json()["document"] == restored.json()["document"]
    assert client.get("/api/designs/" + root["document_id"]).status_code == 404
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM design_versioned_edits").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM designs").fetchone()[0] == 0


@pytest.mark.parametrize("kind", ["agent", "price", "font", "duplicate", "origin", "oversized"])
def test_http_copy_rejects_unsupported_or_ambiguous_commands(confirmed_request, kind):
    client, db, _, url, request = confirmed_request
    original = client.post(url, json=request)
    assert original.status_code == 201, original.text
    root = original.json()["document"]
    base = "/api/design-candidates/" + root["document_id"]
    title = next(node for node in root["nodes"] if node["role"] == "title")
    command = {
        "command_id": "http_reject_01",
        "expected_revision": 1,
        "actor": "user",
        "operations": [{"op": "set_text", "node_id": title["node_id"], "text": "新品 XYZ"}],
    }
    headers = {"content-type": "application/json"}
    if kind == "agent":
        command["actor"] = "agent"
    elif kind == "price":
        command["operations"] = [{"op": "set_price", "price": "1.00", "source_text": "1"}]
    elif kind == "font":
        command["font_fingerprint"] = "0" * 64
    elif kind == "origin":
        headers["origin"] = "https://example.com"
    body = json.dumps(command, ensure_ascii=False)
    if kind == "duplicate":
        body = body.replace('"actor":', '"actor": "agent", "actor":', 1)
        assert body.count('"actor":') == 2
    elif kind == "oversized":
        body += " " * 8193
    result = client.post(base + "/commands", content=body, headers=headers)
    assert result.status_code == {"origin": 403, "oversized": 413}.get(kind, 422)
    assert client.get(base).json() == original.json()
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM design_versioned_edits").fetchone()[0] == 0


def test_http_replay_and_exact_preview_survive_unavailable_font(confirmed_request, monkeypatch):
    client, db, _, url, request = confirmed_request
    preview_request = dict(request)
    del preview_request["expected_preview_sha256"]
    preview = client.post(url.replace("confirm", "brand-preview.png"), json=preview_request)
    assert preview.status_code == 200
    response = client.post(url, json=request)
    assert response.status_code == 201, response.text
    root = response.json()["document"]
    base = "/api/design-candidates/" + root["document_id"]
    title = next(node for node in root["nodes"] if node["role"] == "title")
    command = {
        "command_id": "http_font_replay",
        "expected_revision": 1,
        "actor": "user",
        "operations": [{"op": "set_text", "node_id": title["node_id"], "text": "新品 XYZ XYZ"}],
    }
    first = client.post(base + "/commands", json=command)
    assert first.status_code == 200, first.text
    result = first.json()
    # Simulate the startup state when the operator's physical font is unavailable.
    monkeypatch.setattr(client.app.state, "template_preview_font", None)
    replay = client.post(base + "/commands", json=command)
    assert replay.status_code == 200, replay.text
    assert replay.json() == result | {"replayed": True}
    changed = command | {
        "operations": [{"op": "set_text", "node_id": title["node_id"], "text": "新品 ABC"}]
    }
    assert client.post(base + "/commands", json=changed).status_code == 409
    fresh = changed | {"command_id": "http_font_fresh", "expected_revision": 2}
    rejected = client.post(base + "/commands", json=fresh)
    assert rejected.status_code == 503
    assert rejected.json()["error"]["code"] == "BRAND_PREVIEW_UNAVAILABLE"
    assert client.get(base).json()["document"] == result["document"]
    original = client.get(base + "/revisions/1/preview.png")
    assert original.status_code == 200
    assert original.content == preview.content
    current = client.get(base + "/revisions/2/preview.png")
    assert current.status_code == 200
    assert current.content != original.content
    assert current.headers["x-preview-binding-sha256"] == result["binding_sha256"]
    for number, image in [(1, original), (2, current)]:
        assert image.headers["content-type"] == "image/png"
        assert image.headers["cache-control"] == "no-store"
        assert image.headers["x-design-release-ready"] == "false"
        assert image.headers["x-template-preview-only"] == "true"
        assert image.headers["x-design-revision"] == str(number)
        digest = hashlib.sha256(image.content).hexdigest()
        assert image.headers["x-preview-png-sha256"] == digest
    assert client.get(base + "/revisions/3/preview.png").status_code == 404
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM design_versioned_edits").fetchone()[0] == 1
