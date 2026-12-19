"""Opt-in real Chromium smoke over a trusted, synthetic V2 design.

No public V2 creation, model calls, or mocked design/approval responses.
"""

from __future__ import annotations

import io
import tempfile
from decimal import Decimal
from pathlib import Path

from browser_support import chromium_launch_options
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from server_support import local_backend

from app.designs.brand_registry import load_brand_registry
from app.designs.service import DesignManager


def run(directory: Path) -> None:
    fixture = Path(__file__).resolve().parents[1] / "docs/examples/brand-registry.synthetic.json"
    registry = load_brand_registry(fixture)
    pin = registry.entries[0].pin
    product = io.BytesIO()
    Image.new("RGB", (32, 32), "#cf745c").save(product, format="PNG")
    manager = DesignManager(
        directory / "designs.sqlite3", directory / "assets", brand_registry=registry
    )
    try:
        doc = manager.create_branded(
            brand_pin=pin,
            title="夏日特惠",
            price=Decimal("19.90"),
            product_bytes=product.getvalue(),
            cta="立即购买",
        )
    finally:
        manager.close()
    with local_backend(directory) as client, sync_playwright() as pw:
        origin = str(client.base_url).rstrip("/")
        endpoint = f"/api/designs/{doc.document_id}"
        browser = pw.chromium.launch(headless=True, **chromium_launch_options())
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(
                origin + f"/canvas?document={doc.document_id}&proposal=obsolete",
                wait_until="networkidle",
            )

            def current():
                response = client.get(endpoint)
                assert response.status_code == 200, response.text
                return response.json()["document"]

            def saved(revision):
                expect(page.locator(".canvas-save-status")).to_have_text(
                    f"已保存 · 版本 {revision}", timeout=15000
                )
                expect(page.locator(".canvas-surface > svg")).to_be_visible()
                assert current()["revision"] == revision

            saved(1)
            expect(page.get_by_label("品牌绑定")).to_contain_text("synthetic-summer v1")
            assert "proposal=" not in page.url
            for label in ("AI 修改", "视觉修复", "背景局部修复", "修改建议"):
                expect(page.get_by_role("button", name=label, exact=True)).to_be_disabled()
            before = current()

            page.get_by_role("button", name="选择活动价图层", exact=True).click()
            expect(page.get_by_label("图层属性")).to_contain_text("品牌只读")
            expect(page.get_by_label("活动价", exact=True)).to_have_count(0)
            expect(page.get_by_role("button", name="解锁图层", exact=True)).to_have_count(0)
            page.get_by_role("button", name="选择商品图层", exact=True).click()
            target = page.locator('g[data-node-id="product"]')
            box = target.bounding_box()
            assert box
            x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + 30, y + 20, steps=4)
            page.mouse.up()
            page.get_by_label("海报画布", exact=True).focus()
            page.keyboard.press("ArrowRight")
            assert current() == before

            page.get_by_role("button", name="选择主标题图层", exact=True).click()
            expect(page.get_by_label("图层颜色", exact=True)).to_have_count(0)
            page.get_by_label("图层文案", exact=True).fill("夏日新品")
            page.get_by_role("button", name="保存修改", exact=True).click()
            saved(2)
            changed = current()
            assert changed["brand_policy"] == before["brand_policy"]
            assert changed["facts"] == before["facts"]
            for old, new in zip(before["nodes"], changed["nodes"], strict=True):
                if old["role"] != "title":
                    assert old == new
                else:
                    assert "".join(line["text"] for line in new["lines"]) == "夏日新品"

            page.get_by_role("button", name="撤销修改", exact=True).click()
            saved(3)
            page.get_by_role("button", name="重做修改", exact=True).click()
            saved(4)
            page.reload(wait_until="networkidle")
            saved(4)

            page.get_by_role("button", name="审核与导出", exact=True).click()
            expect(page.get_by_role("button", name="下载 SVG", exact=True)).to_be_disabled()
            page.get_by_label("已核对该版本的文案、价格和商品图片").check()
            page.get_by_role("button", name="确认当前版本", exact=True).click()
            expect(page.get_by_role("button", name="下载 SVG", exact=True)).to_be_enabled()
            with page.expect_download() as download:
                page.get_by_role("button", name="下载 SVG", exact=True).click()
            path = download.value.path()
            assert path is not None and Path(path).read_bytes().startswith(b"<svg")
            assert current()["revision"] == 4
            assert current()["brand_policy"] == before["brand_policy"]
            assert not errors, errors
            print(
                "PASS: real V2 Canvas brand identity, protected drag/price, copy, history, approval/SVG"
            )
        finally:
            browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="poster-brand-canvas-") as temporary:
        run(Path(temporary))
