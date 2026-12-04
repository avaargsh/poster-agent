"""Real Noto PNG brand previews across the six templates; disposable local service."""

from __future__ import annotations

import hashlib
import os
import tempfile
from io import BytesIO
from pathlib import Path

from browser_canvas_workspace import product_png
from browser_support import chromium_launch_options
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from server_support import local_backend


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


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="poster-brand-preview-") as workspace:
        run(Path(workspace))
