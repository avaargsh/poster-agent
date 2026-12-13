"""Exercise all six Canvas template previews over real loopback HTTP in Chromium."""

from __future__ import annotations

import hashlib
import re
import tempfile
from pathlib import Path

from browser_canvas_workspace import product_png
from browser_support import (
    capture_template_preview_bodies,
    chromium_launch_options,
    template_preview_body,
)
from playwright.sync_api import expect, sync_playwright
from server_support import local_backend

CATALOG = "/api/design-templates"
TITLE = "浏览器合成商品海报"
PRICE = "199.90"


def asset_snapshot(directory):
    return {
        path.relative_to(directory): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in directory.rglob("*")
        if path.is_file()
    }


def exercise(client, directory):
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
    before_assets = asset_snapshot(assets)
    assert before_assets
    catalog = client.get(CATALOG)
    assert catalog.status_code == 200
    pins = {pin["template_id"]: pin for pin in catalog.json()["templates"]}
    assert len(pins) == 6

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, **chromium_launch_options())
        try:
            for width in (1440, 390):
                page = browser.new_page(viewport={"width": width, "height": 960})
                capture_template_preview_bodies(page)
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"{origin}/canvas?document={doc}")
                panel = page.locator(".canvas-template-preview")
                panel.locator("summary").click()
                picker = panel.get_by_role("combobox")
                expect(picker.locator("option")).to_have_count(7)
                title = panel.get_by_label("预览主标题", exact=True)
                title.fill(TITLE)
                panel.get_by_label("预览活动价（元）", exact=True).fill(PRICE)
                panel.locator('input[type="file"]').set_input_files(
                    {"name": "product.png", "mimeType": "image/png", "buffer": product}
                )
                submit = panel.get_by_role("button", name="生成模板预览", exact=True)
                image = panel.get_by_alt_text("模板海报预览")
                for template_id, pin in pins.items():
                    picker.select_option(template_id)
                    path = f"{CATALOG}/{template_id}/preview.svg"
                    with page.expect_response(origin + path) as seen:
                        submit.click()
                    response = seen.value
                    assert response.status == 200, response.text()
                    assert response.request.method == "POST"
                    payload = response.request.post_data_json
                    assert (payload["version"], payload["digest"]) == (
                        pin["version"],
                        pin["digest"],
                    )
                    assert (payload["title"], payload["price"]) == (TITLE, PRICE)
                    assert response.headers["x-template-preview-only"] == "true"
                    assert response.headers["x-design-release-ready"] == "false"
                    assert response.headers["x-template-sha256"] == pin["digest"]
                    assert (
                        response.headers["x-preview-svg-sha256"]
                        == hashlib.sha256(template_preview_body(page, response)).hexdigest()
                    )
                    expect(image).to_have_attribute("src", re.compile(r"^blob:"))
                    dimensions = image.evaluate(
                        "async img => { await img.decode(); "
                        "return [img.naturalWidth, img.naturalHeight]; }"
                    )
                    assert dimensions == [pin["width"], pin["height"]]
                title.fill(TITLE + "修改")
                expect(image).to_have_count(0)
                assert not errors, errors
                page.close()
        finally:
            browser.close()

    assert client.get(doc_url).json() == before
    assert asset_snapshot(assets) == before_assets
    print("Template preview browser acceptance: 12/12 (six templates, desktop and mobile)")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="poster-template-browser-") as workspace:
        directory = Path(workspace)
        with local_backend(directory) as client:
            exercise(client, directory)
