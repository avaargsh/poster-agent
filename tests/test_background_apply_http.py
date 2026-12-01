"""HTTP authorization contract for explicit background application (no model calls)."""

import hashlib
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.designs import routes
from app.designs.commands import CommandResult
from app.designs.templates import create_template

TOKEN = "fixture-exporter-" + "x" * 48
OTHER = "fixture-reader-" + "y" * 48
OPERATION = "mask_" + "1" * 32
DIGEST = "a" * 64


@pytest.fixture
def endpoint(monkeypatch):
    document = create_template(title="Demo", price=Decimal("12"), product_asset_id="product")
    calls = []

    def apply(doc, revision, operation, digest, *, reviewer):
        calls.append((doc, revision, operation, digest, reviewer.principal_id))
        return CommandResult(
            document=document.model_copy(update={"revision": 2}),
            command_id="apply_" + operation,
            replayed=len(calls) > 1,
        )

    reads = []

    def read_application(doc, revision, operation, digest, *, reviewer):
        reads.append((doc, revision, operation, digest, reviewer.principal_id))
        return {
            "document_id": doc,
            "source_revision": revision,
            "operation_id": operation,
            "candidate_sha256": digest,
            "command_id": "apply_" + operation,
            "applied_revision": revision + 1,
            "current_revision": revision + 2,
            "quality_verified": False,
            "release_ready": False,
        }

    repository = SimpleNamespace(
        apply_background_candidate=apply,
        read_background_application=read_application,
    )
    service_reads = reads
    monkeypatch.setattr(
        routes, "_manager", lambda request: SimpleNamespace(repository=lambda: repository)
    )
    monkeypatch.setenv("POSTER_DESIGN_BACKGROUND_APPLY_ENABLED", "1")
    service = FastAPI()
    service.state.application_reads = service_reads
    service.include_router(routes.router)
    service.state.design_reviewer_policy_raw = json.dumps(
        {
            "exporter": {
                "token_sha256": hashlib.sha256(TOKEN.encode()).hexdigest(),
                "scopes": ["export", "repair.apply"],
            },
            "reader": {
                "token_sha256": hashlib.sha256(OTHER.encode()).hexdigest(),
                "scopes": ["export"],
            },
        }
    )
    url = f"/api/designs/{document.document_id}/revisions/1/background-candidates/{OPERATION}/apply"
    return TestClient(service), url, document.document_id, calls


def _headers(token):
    return {"Authorization": "Bearer " + token}


def test_apply_requires_explicit_confirmation_and_separate_grant(endpoint, monkeypatch):
    client, url, _, calls = endpoint
    body = {"candidate_sha256": DIGEST, "confirm": True}
    assert client.post(url, json=body).status_code == 401
    assert client.post(url, json=body, headers=_headers(OTHER)).status_code == 403
    for invalid in (
        {"candidate_sha256": DIGEST},
        {**body, "confirm": False},
        {**body, "confirm": 1},
        {**body, "principal_id": "reader"},
        {**body, "candidate_sha256": "invalid"},
    ):
        assert client.post(url, json=invalid, headers=_headers(TOKEN)).status_code == 422
    assert calls == []
    monkeypatch.delenv("POSTER_DESIGN_BACKGROUND_APPLY_ENABLED")
    assert client.post(url, json=body, headers=_headers(TOKEN)).status_code == 403
    assert calls == []


def test_apply_returns_unapproved_receipt_and_replay(endpoint):
    client, url, doc, calls = endpoint
    body = {"candidate_sha256": DIGEST, "confirm": True}
    first = client.post(url, json=body, headers=_headers(TOKEN))
    assert first.status_code == 201, first.text
    receipt = first.json()
    assert receipt["document"]["revision"] == 2
    assert receipt["command_id"] == "apply_" + OPERATION
    assert receipt["replayed"] is False
    assert receipt["quality_verified"] is False
    assert receipt["release_ready"] is False
    assert first.headers["cache-control"] == "no-store"
    replay = client.post(url, json=body, headers=_headers(TOKEN))
    assert replay.status_code == 200, replay.text
    assert replay.json() == {**receipt, "replayed": True}
    assert calls == [(doc, 1, OPERATION, DIGEST, "exporter")] * 2


def test_apply_requires_named_policy_and_export_scope(endpoint):
    client, url, _, calls = endpoint
    body = {"candidate_sha256": DIGEST, "confirm": True}
    client.app.state.design_reviewer_policy_raw = None
    assert client.post(url, json=body, headers=_headers(TOKEN)).status_code == 403
    client.app.state.design_reviewer_policy_raw = json.dumps(
        {
            "exporter": {
                "token_sha256": hashlib.sha256(TOKEN.encode()).hexdigest(),
                "scopes": ["repair.apply"],
            }
        }
    )
    assert client.post(url, json=body, headers=_headers(TOKEN)).status_code == 403
    assert calls == []


def test_get_application_receipt_uses_both_scopes_and_no_write(endpoint, monkeypatch):
    client, url, doc, calls = endpoint
    params = {"candidate_sha256": DIGEST}
    monkeypatch.delenv("POSTER_DESIGN_BACKGROUND_APPLY_ENABLED")
    assert client.get(url, params=params).status_code == 401
    assert client.get(url, params=params, headers=_headers(OTHER)).status_code == 403
    assert client.get(url, headers=_headers(TOKEN)).status_code == 422
    assert client.get(
        url, params={"candidate_sha256": "bad"}, headers=_headers(TOKEN)
    ).status_code == 422
    assert client.app.state.application_reads == []
    response = client.get(url, params=params, headers=_headers(TOKEN))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "document_id": doc,
        "source_revision": 1,
        "operation_id": OPERATION,
        "candidate_sha256": DIGEST,
        "command_id": "apply_" + OPERATION,
        "applied_revision": 2,
        "current_revision": 3,
        "quality_verified": False,
        "release_ready": False,
    }
    assert client.app.state.application_reads == [(doc, 1, OPERATION, DIGEST, "exporter")]
    assert calls == []
