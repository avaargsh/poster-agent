"""The app exposes a bounded, read-only template-to-SVG HTTP seam."""

from __future__ import annotations

import base64
import hashlib
import json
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


@pytest.mark.parametrize("field", ["version", "digest", "title", "price", "cta", "product_base64"])
def test_preview_rejects_duplicate_json_fields(local_client, product_bytes, field):
    client, db, assets = local_client
    url, req = _case(client, product_bytes)
    # Duplicate keys are ambiguous even when the retained value would be valid.
    payload = json.dumps(req)[:-1] + "," + json.dumps(field) + ":" + json.dumps(req[field]) + "}"
    response = client.post(url, content=payload, headers={"content-type": "application/json"})
    assert response.status_code == 422, response.text[:100]
    assert response.json()["error"]["code"] == "PREVIEW_INVALID"
    assert response.headers["cache-control"] == "no-store"
    assert not db.exists() and not assets.exists()


def test_preview_rejects_malformed_utf8_and_deep_json(local_client, product_bytes):
    client, db, assets = local_client
    url, _ = _case(client, product_bytes)
    for payload in (b"\xff", b"[" * 1500 + b"0" + b"]" * 1500):
        response = client.post(url, content=payload, headers={"content-type": "application/json"})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "PREVIEW_INVALID"
    assert not db.exists() and not assets.exists()


def test_catalog_and_previews_expose_all_six_read_only_contracts(local_client, product_bytes):
    client, db, assets = local_client
    response = client.get(CATALOG)
    assert response.status_code == 200
    catalog = response.json()
    assert catalog["preview_only"] is True
    assert response.headers["cache-control"] == "no-store"
    assert {item["template_id"] for item in catalog["templates"]} == {
        f"{family}-{size}-layout2"
        for family in ("hero", "split", "offer")
        for size in ("square", "portrait")
    }
    assert len(catalog["templates"]) == 6
    for template in catalog["templates"]:
        assert template["version"] == 1
        width, height = template["width"], template["height"]
        assert (width, height) == (
            (1024, 1024) if "square" in template["template_id"] else (1080, 1350)
        )
        slots = {slot["role"]: slot for slot in template["slots"]}
        assert set(slots) == {"title", "product", "price", "cta"}
        assert all(slots[role]["required"] for role in ("title", "product", "price"))
        assert not slots["cta"]["required"]
        req = {
            "version": template["version"],
            "digest": template["digest"],
            "title": "新品<&>",
            "price": "129.90",
            "cta": "立即选购",
            "product_base64": base64.b64encode(product_bytes).decode("ascii"),
        }
        url = f"{CATALOG}/{template['template_id']}/preview.svg"
        result = client.post(url, json=req)
        assert result.status_code == 200, result.text[:100]
        assert result.headers["x-template-preview-only"] == "true"
        assert result.headers["x-design-release-ready"] == "false"
        assert result.headers["x-template-sha256"] == template["digest"]
        assert result.headers["x-preview-svg-sha256"] == hashlib.sha256(result.content).hexdigest()
        root = ElementTree.fromstring(result.content)
        assert (int(root.get("width")), int(root.get("height"))) == (width, height)
        groups = {g.get("data-role"): g for g in root.findall(f"{NS}g")}
        assert set(groups) == set(slots)
        for role, expected in (("title", req["title"]), ("price", "¥129.90"), ("cta", req["cta"])):
            assert "".join(span.text or "" for span in groups[role].iter(f"{NS}tspan")) == expected
        for role, slot in slots.items():
            group = groups[role]
            assert group.get("data-node-id") == slot["slot_id"]
            if role == "product":
                image = group.find(f"{NS}image")
                assert image is not None
                assert [int(image.get(k)) for k in ("x", "y", "width", "height")] == [
                    slot[k] for k in ("x", "y", "width", "height")
                ]
            else:
                clip_id = group.get("clip-path")[5:-1]
                rect = root.find(f"{NS}defs/{NS}clipPath[@id='{clip_id}']/{NS}rect")
                assert rect is not None
                assert [int(rect.get(k)) for k in ("x", "y", "width", "height")] == [
                    slot[k] for k in ("x", "y", "width", "height")
                ]
    assert not db.exists() and not assets.exists()
