"""The app exposes a bounded, read-only template-to-SVG HTTP seam."""

from __future__ import annotations

import base64
import hashlib
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from app.main import app

CATALOG = "/api/design-templates"
NS = "{http://www.w3.org/2000/svg}"


@pytest.fixture
def local_client(tmp_path, monkeypatch):
    db = tmp_path / "design" / "v1.sqlite3"
    assets = tmp_path / "assets"
    monkeypatch.setenv("POSTER_DATA_DIR", str(tmp_path / "posters"))
    monkeypatch.setenv("POSTER_EXECUTION_DB", str(tmp_path / "executions.sqlite3"))
    monkeypatch.setenv("POSTER_CHECKPOINT_DB", str(tmp_path / "checkpoints.sqlite3"))
    monkeypatch.setenv("POSTER_DESIGN_DB", str(db))
    monkeypatch.setenv("POSTER_DESIGN_ASSET_DIR", str(assets))
    with TestClient(app) as client:
        yield client, db, assets


def _case(client, product_bytes):
    result = client.get(CATALOG)
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    records = result.json()["templates"]
    assert len(records) == 6
    pin = next(r for r in records if r["template_id"] == "split-portrait-layout2")
    req = {
        "version": pin["version"],
        "digest": pin["digest"],
        "title": "中文新品 <&>",
        "price": "199.90",
        "cta": "立即预订",
        "product_base64": base64.b64encode(product_bytes).decode("ascii"),
    }
    return f"{CATALOG}/{pin['template_id']}/preview.svg", req


def test_preview_renders_request_without_touching_existing_design(local_client, product_bytes):
    client, db, assets = local_client
    legacy = client.post(
        "/api/designs",
        files={"product": ("product.png", product_bytes, "image/png")},
        data={"title": "历史海报", "price": "199.90"},
    )
    assert legacy.status_code == 201
    legacy_body = legacy.json()
    legacy_svg = client.get(legacy_body["preview_url"]).content
    before = db.read_bytes()
    asset_before = sorted(
        (p.relative_to(assets), p.read_bytes()) for p in assets.rglob("*") if p.is_file()
    )
    url, req = _case(client, product_bytes)
    first = client.post(url, json=req)
    assert first.status_code == 200, first.text
    assert first.headers["content-type"].startswith("image/svg+xml")
    assert first.headers["cache-control"] == "no-store"
    assert first.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in first.headers["content-security-policy"]
    assert first.headers["x-preview-svg-sha256"] == hashlib.sha256(first.content).hexdigest()
    assert first.headers["x-template-sha256"] == req["digest"]
    root = ElementTree.fromstring(first.content)
    assert (root.get("width"), root.get("height")) == ("1080", "1350")

    def role_text(role):
        group = root.find(f"{NS}g[@data-role='{role}']")
        assert group is not None
        return "".join(span.text or "" for span in group.iter(f"{NS}tspan"))

    assert role_text("title") == req["title"]
    assert role_text("price") == "¥199.90"
    assert role_text("cta") == req["cta"]
    image = root.find(f".//{NS}image")
    assert image is not None and image.get("href", "").startswith("data:image/png;base64,")
    assert client.post(url, json=req).content == first.content
    assert db.read_bytes() == before
    assert (
        sorted((p.relative_to(assets), p.read_bytes()) for p in assets.rglob("*") if p.is_file())
        == asset_before
    )
    assert client.get(legacy_body["preview_url"]).content == legacy_svg


@pytest.mark.parametrize(
    ("delta", "status", "code"),
    [
        ({"digest": "1" * 64}, 409, "TEMPLATE_PIN_MISMATCH"),
        ({"version": 2}, 409, "TEMPLATE_PIN_MISMATCH"),
        ({"version": True}, 422, "PREVIEW_INVALID"),
        ({"price": 199.9}, 422, "PREVIEW_INVALID"),
        ({"price": "199.901"}, 422, "PREVIEW_INVALID"),
        ({"price": "0"}, 422, "PREVIEW_INVALID"),
        ({"title": "test\nnew"}, 422, "PREVIEW_INVALID"),
        ({"product_base64": "%%%"}, 422, "ASSET_INVALID"),
        ({"product_base64": "bm90LWEtcG5n"}, 422, "ASSET_INVALID"),
        ({"geometry": {"x": 999}}, 422, "PREVIEW_INVALID"),
    ],
)
def test_preview_validation_fails_closed(local_client, product_bytes, delta, status, code):
    client, _, _ = local_client
    url, req = _case(client, product_bytes)
    response = client.post(url, json=req | delta)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert "product_base64" not in response.text


def test_stream_limit_and_local_only_boundary(local_client, product_bytes, monkeypatch):
    from app.designs import template_preview_routes

    client, _, _ = local_client
    url, req = _case(client, product_bytes)
    assert client.post(url, content=b"not-json").status_code == 415
    assert client.post(url, json=req, headers={"origin": "https://example.com"}).status_code == 403
    monkeypatch.setattr(template_preview_routes, "MAX_PREVIEW_BODY", 50)
    # Iterator omits Content-Length and reaches the app's streaming limit.
    blocked = client.post(
        url, content=iter([b" " * 30, b" " * 25]), headers={"content-type": "application/json"}
    )
    assert blocked.status_code == 413
    assert blocked.json()["error"]["code"] == "ASSET_TOO_LARGE"
