"""HTTP confirmation must preserve measured preview authority and isolation."""

from __future__ import annotations

import json
import sqlite3

import pytest
from test_design_brand_preview_api import _request
from test_design_brand_preview_api import configured as configured
from test_design_branded_composite import brand_face as brand_face
from test_design_branded_composite import kit as kit
from test_design_template_preview_api import local_client as local_client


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
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM design_versioned_candidate_previews"
            ).fetchone()[0]
            == 1
        )
