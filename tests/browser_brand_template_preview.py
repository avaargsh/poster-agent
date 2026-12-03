"""Real Noto PNG previews and trusted V3 storage across six templates."""

from __future__ import annotations

import base64
import hashlib
import os
import sqlite3
import tempfile
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from browser_canvas_workspace import product_png
from browser_support import chromium_launch_options
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from server_support import local_backend

from app.designs.brand_registry import BrandRegistry, load_brand_registry
from app.designs.errors import NotFoundError
from app.designs.models import BrandKitBinding
from app.designs.native_template_candidate import NativeCandidateError
from app.designs.preview_font import configured_preview_font
from app.designs.service import DesignManager
from app.designs.template_identity import TemplateBinding


def run(directory: Path):
    font = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc")
    os.environ.update(
        POSTER_DESIGN_BRAND_REGISTRY_FILE=str(
            Path(__file__).resolve().parents[1] / "docs/examples/brand-registry.synthetic.json"
        ),
        POSTER_TEMPLATE_PREVIEW_FONT_FILE=str(font),
        POSTER_TEMPLATE_PREVIEW_FONT_SHA256=hashlib.sha256(font.read_bytes()).hexdigest(),
        POSTER_TEMPLATE_PREVIEW_FONT_INDEX="2",
        POSTER_TEMPLATE_PREVIEW_FONT_WEIGHT="700",
    )
    accepted = []
    with local_backend(directory) as client, sync_playwright() as pw:
        origin = str(client.base_url).rstrip("/")
        product = product_png()
        created = client.post(
            "/api/designs",
            data={"title": "历史画布", "price": "99.90"},
            files={"product": ("legacy.png", product, "image/png")},
        )
        assert created.status_code == 201, created.text
        doc = created.json()["document"]["document_id"]
        doc_url = f"/api/designs/{doc}"
        before = client.get(doc_url).json()
        assets = directory / "assets"

        def asset_snapshot():
            return {
                path.relative_to(assets): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in assets.rglob("*")
                if path.is_file()
            }

        before_assets = asset_snapshot()
        catalog_url = "/api/design-templates"
        pins = client.get(catalog_url).json()["templates"]
        brand_catalog = client.get(catalog_url + "/brand-preview").json()
        brand = brand_catalog["entries"][0]["pin"]
        browser = pw.chromium.launch(headless=True, **chromium_launch_options())
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(origin + "/canvas?document=" + doc, wait_until="networkidle")
            expect(page.locator(".canvas-save-status")).to_have_text("已保存 · 版本 1")
            panel = page.locator(".canvas-template-preview")
            with page.expect_response(origin + catalog_url + "/brand-preview") as seen:
                panel.locator("summary").click()
            assert seen.value.status == 200
            assert seen.value.json() == brand_catalog
            pickers = panel.get_by_role("combobox")
            expect(pickers).to_have_count(2)
            picker = pickers.first
            brand_picker = pickers.last
            expect(brand_picker.locator("option")).to_have_count(2)
            expect(brand_picker).to_contain_text("synthetic-summer v1")
            brand_picker.select_option(label="synthetic-summer v1")
            title = panel.get_by_label("预览主标题", exact=True)
            title.fill("合成商品新品")
            panel.get_by_label("预览活动价（元）", exact=True).fill("199.90")
            panel.get_by_label("预览按钮文案（可选）", exact=True).fill("立即购买")
            panel.locator('input[type="file"]').set_input_files(
                {"name": "product.png", "mimeType": "image/png", "buffer": product}
            )
            submit = panel.get_by_role("button", name="生成模板预览", exact=True)
            image = panel.get_by_alt_text("模板海报预览")
            for pin in pins:
                picker.select_option(pin["template_id"])
                with page.expect_response(
                    origin + catalog_url + "/" + pin["template_id"] + "/brand-preview.png"
                ) as seen:
                    submit.click()
                response = seen.value
                assert response.status == 200, response.text()
                assert response.request.post_data_json["brand"] == brand
                assert (
                    response.request.post_data_json["font_fingerprint"]
                    == brand_catalog["font_fingerprint"]
                )
                assert response.headers["x-brand-sha256"] == brand["digest"]
                assert response.headers["x-template-sha256"] == pin["digest"]
                assert response.headers["x-design-release-ready"] == "false"
                raw = response.body()
                assert response.headers["x-preview-png-sha256"] == hashlib.sha256(raw).hexdigest()
                accepted.append(
                    (
                        pin,
                        response.request.post_data_json,
                        response.headers["x-preview-candidate-sha256"],
                        raw,
                    )
                )
                with Image.open(BytesIO(raw)) as raster:
                    assert raster.size == (pin["width"], pin["height"])
                    assert raster.getpixel((0, 0)) == (11, 31, 58, 255)
                expect(image).to_be_visible()
                assert image.evaluate(
                    "async img => { await img.decode(); return [img.naturalWidth, img.naturalHeight]; }"
                ) == [pin["width"], pin["height"]]
                expect(panel.get_by_text("品牌 PNG 候选 · 未保存、未审批")).to_be_visible()
            # Selecting no brand explicitly removes the PNG, no silent downgrade.
            brand_picker.select_option("")
            expect(image).to_have_count(0)
            expect(panel.get_by_text("品牌 PNG 候选 · 未保存、未审批")).to_have_count(0)
            with page.expect_response(
                origin + catalog_url + "/" + pins[-1]["template_id"] + "/preview.svg"
            ) as seen:
                submit.click()
            assert seen.value.status == 200
            expect(image).to_be_visible()
            assert not errors, errors
            print("PASS: six real Noto branded PNG previews, exact pins, explicit default switch")
        finally:
            browser.close()
        assert client.get(doc_url).json() == before
        assert asset_snapshot() == before_assets
        assert client.get("/api/design-brand-kits").json()["public_create_enabled"] is False

    # The browser remains preview-only. After the service releases its locks,
    # exercise the trusted local Python confirmation seam using its actual
    # captured requests and receipts, not a mocked save endpoint.
    registry = load_brand_registry(Path(os.environ["POSTER_DESIGN_BRAND_REGISTRY_FILE"]))
    profile = configured_preview_font()
    assert profile is not None and profile.fingerprint == brand_catalog["font_fingerprint"]
    db = directory / "designs.sqlite3"
    manager = DesignManager(db, assets, brand_registry=registry)
    stored = []
    confirmed_pngs = {}
    try:
        for index, (pin, payload, receipt, raw) in enumerate(accepted):
            args = dict(
                template_pin=TemplateBinding(pin["template_id"], pin["version"], pin["digest"]),
                brand_pin=BrandKitBinding.model_validate(payload["brand"]),
                title=payload["title"],
                price=Decimal(payload["price"]),
                cta=payload["cta"],
                product_bytes=base64.b64decode(payload["product_base64"], validate=True),
                profile=profile,
                expected_preview_sha256=receipt,
            )
            assert args["product_bytes"] == product
            if index == 0:
                try:
                    manager.create_confirmed_template_candidate(
                        **(args | {"price": Decimal("1.00")})
                    )
                except NativeCandidateError as exc:
                    assert exc.code == "PREVIEW_RECEIPT_MISMATCH"
                else:
                    raise AssertionError("stale preview accepted")
                with sqlite3.connect(db) as connection:
                    assert (
                        connection.execute(
                            "SELECT count(*) FROM design_versioned_candidates"
                        ).fetchone()[0]
                        == 0
                    )
            candidate = manager.create_confirmed_template_candidate(**args)
            assert (
                candidate.schema_version == 3 and candidate.source.binding == args["template_pin"]
            )
            assert candidate.brand_policy.pin == args["brand_pin"]
            assert (candidate.page.width, candidate.page.height) == (pin["width"], pin["height"])
            assert manager.create_confirmed_template_candidate(**args) == candidate
            evidence = manager.repository().read_versioned_candidate_preview(candidate.document_id)
            assert evidence.png == raw
            assert evidence.receipt.preview_sha256 == receipt
            assert evidence.receipt.font.fingerprint == profile.fingerprint
            confirmed_pngs[candidate.document_id] = evidence
            stored.append(candidate)
        assert len({item.document_id for item in stored}) == 6
        with sqlite3.connect(db) as connection:
            assert (
                connection.execute(
                    "SELECT count(*) FROM design_versioned_candidate_previews"
                ).fetchone()[0]
                == 6
            )
        assert manager.repository().get(doc).model_dump(mode="json") == before["document"]
    finally:
        manager.close()
    reopened = DesignManager(db, assets, brand_registry=BrandRegistry())
    try:
        repository = reopened.repository()
        for item in stored:
            assert repository.get_versioned_candidate(item.document_id) == item
            assert (
                repository.read_versioned_candidate_preview(item.document_id)
                == confirmed_pngs[item.document_id]
            )
            assert repository.read_versioned_candidate_assets(item) == {
                item.asset_refs[0].asset_id: product
            }
            try:
                repository.approval_target(item.document_id)
            except NotFoundError:
                pass
            else:
                raise AssertionError("V3 candidate entered legacy approval")
        assert repository.get(doc).model_dump(mode="json") == before["document"]
    finally:
        reopened.close()
    print(
        "PASS: six captured Chromium preview receipts → trusted V3 exact PNG evidence/replay/restart; legacy approval denied"
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="poster-brand-preview-") as workspace:
        run(Path(workspace))
