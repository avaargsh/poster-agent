"""HTTP lifecycle tests for persistent V3 template candidates."""

from __future__ import annotations

import base64
import json
import sqlite3
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from app.main import app

CATALOG = "/api/design-templates"
CANDIDATES = "/api/design-candidates"


@pytest.fixture
def local_client(tmp_path, monkeypatch):
    db = tmp_path / "design" / "v3.sqlite3"
    assets = tmp_path / "assets"
    monkeypatch.setenv("POSTER_DATA_DIR", str(tmp_path / "posters"))
    monkeypatch.setenv("POSTER_EXECUTION_DB", str(tmp_path / "executions.sqlite3"))
    monkeypatch.setenv("POSTER_CHECKPOINT_DB", str(tmp_path / "checkpoints.sqlite3"))
    monkeypatch.setenv("POSTER_DESIGN_DB", str(db))
    monkeypatch.setenv("POSTER_DESIGN_ASSET_DIR", str(assets))
    with TestClient(app) as client:
        yield client, db


def payload(client, product_bytes):
    response = client.get(CATALOG)
    assert response.status_code == 200
    template = next(
        item
        for item in response.json()["templates"]
        if item["template_id"] == "split-portrait-layout2"
    )
    return {
        "template_id": template["template_id"],
        "version": template["version"],
        "digest": template["digest"],
        "title": "智能声波电动牙刷",
        "price": "199.90",
        "cta": "立即预订",
        "product_base64": base64.b64encode(product_bytes).decode("ascii"),
    }


def create_candidate(client, product_bytes):
    response = client.post(CANDIDATES, json=payload(client, product_bytes))
    assert response.status_code == 201, response.text
    return response.json()


def test_create_read_title_edit_and_history_are_persisted_separately(local_client, product_bytes):
    client, db = local_client
    created = create_candidate(client, product_bytes)
    original = created["document"]
    document_id = original["document_id"]

    assert original["schema_version"] == 3
    assert original["revision"] == 1
    assert document_id.startswith("doc_")
    assert not document_id.startswith("doc_v2_")
    assert original["source"]["template_version"] == 1
    assert len(original["source"]["template_digest"]) == 64
    assert original["asset_refs"][0]["sha256"]
    assert original["asset_refs"][0]["media_type"] == "image/png"
    assert original["asset_refs"][0]["byte_size"] == len(product_bytes)
    assert created["release_ready"] is False

    first_preview = client.get(created["preview_url"])
    assert first_preview.status_code == 200, first_preview.text
    assert first_preview.headers["content-type"].startswith("image/svg+xml")
    assert first_preview.headers["cache-control"] == "no-store"
    assert first_preview.headers["x-template-preview-only"] == "true"
    assert first_preview.headers["x-design-release-ready"] == "false"
    assert len(first_preview.headers["x-preview-svg-sha256"]) == 64
    assert len(first_preview.headers["x-revision-render-target-sha256"]) == 64
    svg_root = ElementTree.fromstring(first_preview.content)
    title_group = next(
        group for group in svg_root.iter("{http://www.w3.org/2000/svg}g")
        if group.get("data-node-id") == "headline"
    )
    assert "".join(
        span.text or "" for span in title_group.iter("{http://www.w3.org/2000/svg}tspan")
    ) == "智能声波电动牙刷"
    assert svg_root.find(".//{http://www.w3.org/2000/svg}image") is not None

    first = client.get(f"{CANDIDATES}/{document_id}")
    assert first.status_code == 200, first.text
    assert first.json()["document"] == original
    assert first.json()["release_ready"] is False

    edited = client.patch(
        f"{CANDIDATES}/{document_id}/title",
        json={"expected_revision": 1, "title": "双十一限时优惠"},
    )
    assert edited.status_code == 200, edited.text
    second = edited.json()["document"]
    assert second["revision"] == 2
    assert second["document_id"] == document_id
    assert next(n for n in second["nodes"] if n["role"] == "title")["lines"][0]["text"] == (
        "双十一限时优惠"
    )
    assert second["source"] == original["source"]
    assert second["asset_refs"] == original["asset_refs"]
    assert second["facts"] == original["facts"]
    assert edited.json()["release_ready"] is False
    second_preview = client.get(edited["preview_url"])
    assert second_preview.status_code == 200, second_preview.text
    assert second_preview.content != first_preview.content
    second_svg = ElementTree.fromstring(second_preview.content)
    second_title = next(
        group for group in second_svg.iter("{http://www.w3.org/2000/svg}g")
        if group.get("data-node-id") == "headline"
    )
    assert "".join(
        span.text or "" for span in second_title.iter("{http://www.w3.org/2000/svg}tspan")
    ) == "双十一限时优惠"

    historical = client.get(f"{CANDIDATES}/{document_id}/revisions/1")
    assert historical.status_code == 200
    assert historical.json()["document"] == original
    latest = client.get(f"{CANDIDATES}/{document_id}/revisions/2")
    assert latest.status_code == 200
    assert latest.json()["document"] == second

    history = client.get(f"{CANDIDATES}/{document_id}/revisions?limit=1")
    assert history.status_code == 200
    assert history.json()["head_revision"] == 2
    assert [item["revision"] for item in history.json()["revisions"]] == [2]
    cursor = history.json()["next_cursor"]
    assert cursor == 2
    older = client.get(f"{CANDIDATES}/{document_id}/revisions?cursor={cursor}")
    assert older.status_code == 200
    assert [item["revision"] for item in older.json()["revisions"]] == [1]

    stale = client.patch(
        f"{CANDIDATES}/{document_id}/title",
        json={"expected_revision": 1, "title": "过期覆盖"},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "REVISION_CONFLICT"

    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM designs").fetchone()[0] == 0
        assert (
            connection.execute("SELECT COUNT(*) FROM design_versioned_title_revisions").fetchone()[
                0
            ]
            == 1
        )


@pytest.mark.parametrize(
    ("delta", "status", "code"),
    [
        ({"digest": "0" * 64}, 409, "TEMPLATE_PIN_MISMATCH"),
        ({"version": True}, 422, "CANDIDATE_INVALID"),
        ({"price": "199.999"}, 422, "CANDIDATE_INVALID"),
        ({"price": "0"}, 422, "CANDIDATE_INVALID"),
        ({"title": "标题\\n注入"}, 422, "CANDIDATE_INVALID"),
        ({"product_base64": "%%%"}, 422, "ASSET_INVALID"),
        ({"geometry": {"x": 999}}, 422, "CANDIDATE_INVALID"),
    ],
)
def test_create_rejects_invalid_candidate_inputs_without_persisting(
    local_client, product_bytes, delta, status, code
):
    client, db = local_client
    request = payload(client, product_bytes) | delta
    response = client.post(CANDIDATES, json=request)
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code
    if db.exists():
        with sqlite3.connect(db) as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM design_versioned_candidates"
            ).fetchone()[0]
            assert count == 0


def test_create_rejects_duplicate_json_keys(local_client, product_bytes):
    client, _ = local_client
    request = payload(client, product_bytes)
    body = json.dumps(request).replace(
        '"title": "智能声波电动牙刷"',
        '"title": "智能声波电动牙刷", "title": "覆盖标题"',
    )
    response = client.post(
        CANDIDATES,
        content=body,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CANDIDATE_INVALID"


def test_title_edit_rejects_missing_document_and_unknown_revision(local_client):
    client, _ = local_client
    missing = "doc_" + "a" * 32
    response = client.patch(
        f"{CANDIDATES}/{missing}/title",
        json={"expected_revision": 1, "title": "新品"},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
    revision = client.get(f"{CANDIDATES}/{missing}/revisions/1")
    assert revision.status_code == 404
    assert revision.json()["error"]["code"] == "NOT_FOUND"
