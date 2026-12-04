"""HTTP confirmation and read-only history for persisted native V3 candidates."""

from __future__ import annotations

import sqlite3

import pytest
from test_design_brand_preview_api import _request
from test_design_brand_preview_api import configured as configured
from test_design_template_preview_api import local_client as local_client


def _preview(client, product_bytes, policy):
    catalog = client.get("/api/design-templates/brand-preview")
    assert catalog.status_code == 200, catalog.text
    preview_url, payload = _request(client, product_bytes, policy, catalog.json())
    preview = client.post(preview_url, json=payload)
    assert preview.status_code == 200, preview.text
    return preview_url, payload, preview


def test_confirm_persists_only_the_exact_measured_branded_preview(
    configured, local_client, product_bytes
):
    policy, _ = configured
    client, db, assets = local_client
    preview_url, payload, preview = _preview(client, product_bytes, policy)
    confirm_url = preview_url.replace("brand-preview.png", "confirm")
    confirmed = client.post(
        confirm_url,
        json=payload
        | {"expected_preview_sha256": preview.headers["x-preview-candidate-sha256"]},
    )
    assert confirmed.status_code == 201, confirmed.text
    result = confirmed.json()
    document = result["document"]
    document_id = document["document_id"]

    assert document["schema_version"] == 3
    assert document["revision"] == 1
    assert document_id.startswith("doc_")
    assert not document_id.startswith(("doc_v2_", "draft_"))
    assert document["source"]["template_id"] == "split-portrait-layout2"
    assert document["source"]["template_digest"] == preview.headers["x-template-sha256"]
    assert document["brand_policy"]["pin"] == policy.pin.model_dump(mode="json")
    assert result["release_ready"] is False
    assert result["candidate_status"] == "persisted_unapproved"

    current = client.get(f"/api/design-candidates/{document_id}")
    assert current.status_code == 200, current.text
    assert current.json()["document"] == document
    assert current.json()["release_ready"] is False

    history = client.get(f"/api/design-candidates/{document_id}/revisions")
    assert history.status_code == 200, history.text
    assert history.json()["head_revision"] == 1
    assert [item["revision"] for item in history.json()["revisions"]] == [1]
    assert history.json()["revisions"][0]["title"] == "新品 ABC"

    first = client.get(f"/api/design-candidates/{document_id}/revisions/1")
    assert first.status_code == 200, first.text
    assert first.json()["document"] == document
    assert first.json()["release_ready"] is False
    missing = client.get(f"/api/design-candidates/{document_id}/revisions/2")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"

    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM design_versioned_candidates"
        ).fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM designs").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM design_approvals").fetchone()[0] == 0
    assert list(assets.iterdir())


def test_confirmation_rejects_changed_inputs_after_preview_without_storage(
    configured, local_client, product_bytes
):
    policy, _ = configured
    client, db, assets = local_client
    preview_url, payload, preview = _preview(client, product_bytes, policy)
    confirm_url = preview_url.replace("brand-preview.png", "confirm")
    changed = client.post(
        confirm_url,
        json=payload
        | {
            "title": "新品 XYZ",
            "expected_preview_sha256": preview.headers["x-preview-candidate-sha256"],
        },
    )
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "PREVIEW_RECEIPT_MISMATCH"
    assert not db.exists()
    assert not assets.exists()


def test_confirmation_requires_the_preview_receipt(configured, local_client, product_bytes):
    policy, _ = configured
    client, db, assets = local_client
    preview_url, payload, _ = _preview(client, product_bytes, policy)
    confirm_url = preview_url.replace("brand-preview.png", "confirm")
    missing = client.post(confirm_url, json=payload)
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "PREVIEW_INVALID"
    assert not db.exists()
    assert not assets.exists()


def test_candidate_history_rejects_invalid_cursor_and_missing_identity(
    configured, local_client, product_bytes
):
    policy, _ = configured
    client, _, _ = local_client
    preview_url, payload, preview = _preview(client, product_bytes, policy)
    confirm_url = preview_url.replace("brand-preview.png", "confirm")
    document = client.post(
        confirm_url,
        json=payload
        | {"expected_preview_sha256": preview.headers["x-preview-candidate-sha256"]},
    ).json()["document"]
    document_id = document["document_id"]

    invalid = client.get(f"/api/design-candidates/{document_id}/revisions?cursor=129")
    assert invalid.status_code == 422
    missing = client.get("/api/design-candidates/doc_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"
