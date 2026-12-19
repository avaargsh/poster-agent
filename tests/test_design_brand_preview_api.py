"""Real local HTTP brand preview: trust exact pins, emit pixels, never persist."""

import hashlib
import json
from io import BytesIO

import pytest
from PIL import Image
from test_design_branded_composite import brand_face as brand_face
from test_design_branded_composite import kit as kit
from test_design_branded_composite import profile as profile
from test_design_template_preview_api import _case
from test_design_template_preview_api import local_client as local_client

from app.designs.models import BrandPolicy


@pytest.fixture
def configured(monkeypatch, tmp_path, brand_face, kit):
    font = tmp_path / "synthetic.ttf"
    font.write_bytes(brand_face.data)
    registry = tmp_path / "brands.json"
    policy = BrandPolicy(kit=kit, pin=kit.binding)
    registry.write_text(
        json.dumps({"schema_version": 1, "entries": [policy.model_dump(mode="json")]})
    )
    monkeypatch.setenv("POSTER_DESIGN_BRAND_REGISTRY_FILE", str(registry))
    monkeypatch.setenv("POSTER_TEMPLATE_PREVIEW_FONT_FILE", str(font))
    monkeypatch.setenv("POSTER_TEMPLATE_PREVIEW_FONT_SHA256", brand_face.sha256)
    monkeypatch.setenv("POSTER_TEMPLATE_PREVIEW_FONT_INDEX", "0")
    monkeypatch.setenv("POSTER_TEMPLATE_PREVIEW_FONT_WEIGHT", "700")
    return policy, font


def _request(client, product_bytes, policy, catalog):
    url, req = _case(client, product_bytes)
    req["title"] = "新品 ABC"
    req["cta"] = "立即选购"
    req["brand"] = policy.pin.model_dump(mode="json")
    req["font_fingerprint"] = catalog["font_fingerprint"]
    return url.replace("preview.svg", "brand-preview.png"), req


def test_real_six_brand_previews(configured, local_client, product_bytes):
    policy, font = configured
    client, db, assets = local_client
    response = client.get("/api/design-templates/brand-preview")
    assert response.status_code == 200, response.text
    catalog = response.json()
    assert catalog["preview_only"] is True
    assert catalog["entries"] == [policy.model_dump(mode="json")]
    assert catalog["font_weight"] == 700
    # The lifespan uses immutable font bytes, not a request-time file read.
    font.unlink()
    _, req = _request(client, product_bytes, policy, catalog)
    for pin in client.get("/api/design-templates").json()["templates"]:
        url = f"/api/design-templates/{pin['template_id']}/brand-preview.png"
        first = client.post(url, json=req | {"version": pin["version"], "digest": pin["digest"]})
        assert first.status_code == 200, first.text[:200]
        assert first.headers["content-type"] == "image/png"
        assert first.headers["x-brand-sha256"] == policy.pin.digest
        assert first.headers["x-template-sha256"] == pin["digest"]
        assert first.headers["x-preview-font-fingerprint"] == catalog["font_fingerprint"]
        assert first.headers["x-preview-png-sha256"] == hashlib.sha256(first.content).hexdigest()
        assert first.headers["x-template-preview-only"] == "true"
        assert first.headers["x-design-release-ready"] == "false"
        with Image.open(BytesIO(first.content)) as image:
            assert image.size == (pin["width"], pin["height"])
            assert image.getpixel((0, 0)) == (255, 255, 255, 255)
            colors = {color for _, color in image.getcolors(maxcolors=4096)}
            assert (23, 37, 84, 255) in colors and (153, 27, 27, 255) in colors
    assert not db.exists() and not assets.exists()


@pytest.mark.parametrize("kind", ["brand", "version", "font", "template", "kit", "glyph", "origin"])
def test_brand_rejections(configured, local_client, product_bytes, kind):
    policy, _ = configured
    client, db, assets = local_client
    catalog = client.get("/api/design-templates/brand-preview").json()
    url, req = _request(client, product_bytes, policy, catalog)
    headers = {}
    if kind == "brand":
        req["brand"]["digest"] = "0" * 64
    elif kind == "version":
        req["brand"]["version"] += 1
    elif kind == "font":
        req["font_fingerprint"] = "0" * 64
    elif kind == "template":
        req["digest"] = "0" * 64
    elif kind == "kit":
        req["kit"] = policy.kit.model_dump(mode="json")
    elif kind == "glyph":
        req["title"] = "🙃"
    elif kind == "origin":
        headers["origin"] = "https://example.com"
    response = client.post(url, json=req, headers=headers)
    assert response.status_code == {"kit": 422, "glyph": 422, "origin": 403}.get(kind, 409)
    assert not db.exists() and not assets.exists()


def test_no_font_keeps_legacy_preview_available(monkeypatch, local_client, product_bytes):
    for key in ("FILE", "SHA256", "INDEX", "WEIGHT"):
        monkeypatch.delenv(f"POSTER_TEMPLATE_PREVIEW_FONT_{key}", raising=False)
    client, db, assets = local_client
    response = client.get("/api/design-templates/brand-preview")
    assert response.status_code == 200
    assert response.json() == {
        "preview_only": True,
        "entries": [],
        "font_fingerprint": None,
        "font_weight": None,
    }
    url, req = _case(client, product_bytes)
    assert client.post(url, json=req).status_code == 200
    assert not db.exists() and not assets.exists()


@pytest.mark.parametrize("key", ["SHA256", "INDEX", "WEIGHT", "FILE"])
def test_invalid_font_isolated(configured, monkeypatch, local_client, product_bytes, key):
    # local_client has already snapshotted the correct config; restart for a bad pin.
    _, font = configured
    client, _, _ = local_client
    assert client.get("/api/design-templates/brand-preview").json()["entries"]
    # Direct loader isolates malformed configuration without touching storage.
    from app.designs.preview_font import configured_preview_font

    monkeypatch.setenv(f"POSTER_TEMPLATE_PREVIEW_FONT_{key}", "invalid")
    assert configured_preview_font() is None
    assert client.get("/api/design-templates/brand-preview").json()["entries"]
    assert font.exists()


@pytest.mark.parametrize("restriction", ["logo", "weight", "contrast"])
def test_incompatible_brand_does_not_silently_fall_back(
    configured, monkeypatch, tmp_path, product_bytes, restriction
):
    from fastapi.testclient import TestClient

    from app.main import app

    policy, _ = configured
    content = policy.kit.model_dump(mode="python")
    if restriction == "logo":
        content["logo"] = {
            "asset_id": "logo",
            "sha256": "a" * 64,
            "media_type": "image/png",
            "byte_size": 24,
        }
    elif restriction == "weight":
        content["font_weights"] = (400,)
    else:
        content["palette"]["accent"] = "#ffffff"
    kit = type(policy.kit).model_validate(content)
    policy = BrandPolicy(kit=kit, pin=kit.binding)
    registry = tmp_path / "restricted.json"
    registry.write_text(
        json.dumps({"schema_version": 1, "entries": [policy.model_dump(mode="json")]})
    )
    monkeypatch.setenv("POSTER_DESIGN_BRAND_REGISTRY_FILE", str(registry))
    db = tmp_path / "designs.sqlite3"
    monkeypatch.setenv("POSTER_DESIGN_DB", str(db))
    monkeypatch.setenv("POSTER_DESIGN_ASSET_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("POSTER_EXECUTION_DB", str(tmp_path / "executions.sqlite3"))
    monkeypatch.setenv("POSTER_CHECKPOINT_DB", str(tmp_path / "checkpoints.sqlite3"))
    monkeypatch.setenv("POSTER_DATA_DIR", str(tmp_path / "posters"))
    with TestClient(app) as client:
        catalog = client.get("/api/design-templates/brand-preview").json()
        assert bool(catalog["entries"]) == (restriction == "contrast")
        url, req = _request(client, product_bytes, policy, catalog)
        result = client.post(url, json=req)
        assert result.status_code == 422
        assert result.json()["error"]["code"] == "BRAND_PREVIEW_INVALID"
        assert not db.exists() and not (tmp_path / "assets").exists()
