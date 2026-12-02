"""UI task lifecycle with a deterministic CLI stand-in and real HTTP backend."""

import tempfile
from pathlib import Path

from browser_canvas_workspace import product_png
from browser_support import chromium_launch_options
from fake_codex import write_fake_codex
from playwright.sync_api import expect, sync_playwright
from server_support import local_backend


def mobile_tool_handoff(page, origin, output):
    """Follow the complete stacked-layout flow without hunting for offscreen controls."""
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    created = page.request.post(
        origin + "/api/designs",
        multipart={
            "title": "移动端原始标题",
            "price": "99.90",
            "product": {
                "name": "product.png",
                "mimeType": "image/png",
                "buffer": product_png(),
            },
        },
    )
    assert created.status == 201
    document_id = created.json()["document"]["document_id"]
    api = origin + "/api/designs/" + document_id
    page.goto(origin + "/canvas?document=" + document_id, wait_until="networkidle")
    stage = page.get_by_role("region", name="设计预览", exact=True)
    toolbar = page.locator(".canvas-history-actions")
    expect(stage).not_to_be_focused()

    def panel(name):
        return page.get_by_role("complementary", name=name, exact=True)

    def revealed(name):
        target = panel(name)
        expect(target).to_be_focused()
        expect(target.get_by_role("heading", name=name, exact=True)).to_be_in_viewport()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        return target

    def open_tool(name):
        trigger = toolbar.get_by_role("button", name=name, exact=True)
        trigger.click()
        target = revealed(name)
        expect(trigger).to_have_attribute("aria-pressed", "true")
        return target

    def revision():
        return page.request.get(api).json()["document"]["revision"]

    def previewed(return_label, title):
        expect(stage).to_be_focused()
        expect(page.locator(".canvas-surface")).to_contain_text(title)
        expect(page.locator(".canvas-paper")).to_be_in_viewport(ratio=0.95)
        status = "只读建议预览 · 基于版本 1" if title == "AI 测试标题" else "当前保存版本 1"
        expect(stage.get_by_text(status, exact=True)).to_be_in_viewport()
        button = stage.get_by_role("button", name=return_label, exact=True)
        expect(button).to_be_in_viewport()
        assert revision() == 1
        return button

    agent = open_tool("AI 修改")
    agent.get_by_label("AI 修改需求", exact=True).fill("把标题改为AI 测试标题")
    agent.get_by_role("button", name="使用 Codex 生成建议", exact=True).click()
    open_proposal = agent.get_by_role("button", name="查看并预览建议", exact=True)
    expect(open_proposal).to_be_visible(timeout=15000)
    assert revision() == 1
    open_proposal.click()
    proposals = revealed("修改建议")
    expect(toolbar.get_by_role("button", name="AI 修改", exact=True)).to_have_attribute(
        "aria-pressed", "false"
    )
    expect(proposals.get_by_role("button", name="应用修改建议", exact=True)).to_be_disabled()
    # A failed read-only preview must leave the user at the recovery controls.
    pattern = "**/proposals/*/preview.svg"
    page.route(pattern, lambda route: route.abort("failed"))
    proposals.get_by_role("button", name="预览建议", exact=True).click()
    expect(proposals.get_by_role("alert")).to_be_visible()
    expect(stage).not_to_be_focused()
    assert revision() == 1
    page.unroute(pattern)
    proposals.get_by_role("button", name="预览建议", exact=True).click()
    back = previewed("返回修改建议", "AI 测试标题")
    page.screenshot(path=str(output / "mobile-proposal-preview.png"))
    page.get_by_role("region", name="海报画布", exact=True).focus()
    page.keyboard.press("ArrowRight")
    assert revision() == 1
    back.click()
    revealed("修改建议")
    proposals.get_by_role("button", name="当前设计", exact=True).click()
    previewed("返回修改建议", "移动端原始标题").click()
    revealed("修改建议")
    expect(proposals.get_by_role("button", name="应用修改建议", exact=True)).to_be_disabled()
    proposals.get_by_role("button", name="预览建议", exact=True).click()
    previewed("返回修改建议", "AI 测试标题").click()
    revealed("修改建议")
    proposals.get_by_role("button", name="应用修改建议", exact=True).click()
    expect(page.locator(".canvas-save-status")).to_have_text("已保存 · 版本 2")
    expect(proposals.get_by_text("已应用于版本 2", exact=True)).to_be_visible()
    expect(stage).not_to_be_focused()
    export = open_tool("审核与导出")
    expect(export.get_by_role("button", name="下载 SVG", exact=True)).to_be_disabled()
    export.get_by_role("checkbox").check()
    export.get_by_role("button", name="确认当前版本", exact=True).click()
    expect(export.get_by_text("已确认 · 版本 2", exact=True)).to_be_visible()
    with page.expect_download() as event:
        export.get_by_role("button", name="下载 SVG", exact=True).click()
    assert event.value.suggested_filename == document_id + "-v2.svg"
    assert (
        Path(event.value.path()).read_bytes()
        == page.request.get(api + "/revisions/2/preview.svg").body()
    )
    export.get_by_role("button", name="关闭导出", exact=True).click()
    expect(panel("图层属性")).to_be_focused()
    expect(toolbar.get_by_role("button", name="审核与导出", exact=True)).to_have_attribute(
        "aria-pressed", "false"
    )
    assert revision() == 2

    # Both other stacked breakpoints, and all tool toggles, share the handoff.
    for width in (320, 768):
        page.set_viewport_size({"width": width, "height": 844})
        for name in ("视觉修复", "背景局部修复", "历史版本"):
            open_tool(name)
        history = panel("历史版本")
        history.get_by_role("button", name="预览版本 1", exact=True).click()
        expect(stage).to_be_focused()
        expect(page.locator(".canvas-surface")).to_contain_text("移动端原始标题")
        expect(stage.get_by_text("只读历史预览 · 版本 1", exact=True)).to_be_in_viewport()
        stage.get_by_role("button", name="返回历史版本", exact=True).click()
        revealed("历史版本")
        history.get_by_role("button", name="关闭历史", exact=True).click()
        expect(panel("图层属性")).to_be_focused()
        assert revision() == 2

    page.set_viewport_size({"width": 1440, "height": 1000})
    trigger = toolbar.get_by_role("button", name="AI 修改", exact=True)
    trigger.click()
    expect(trigger).to_be_focused()
    expect(panel("AI 修改").get_by_role("heading", name="AI 修改", exact=True)).to_be_in_viewport()
    assert not errors, errors
    print(
        "PASS: stacked AI → proposal → read-only preview → explicit apply → approved SVG, tool handoff at 320/390/768 and desktop unchanged"
    )


def run(origin, output):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, **chromium_launch_options())
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            response = page.request.post(
                origin + "/api/designs",
                multipart={
                    "title": "原始标题",
                    "price": "99.90",
                    "product": {
                        "name": "product.png",
                        "mimeType": "image/png",
                        "buffer": product_png(),
                    },
                },
            )
            assert response.status == 201
            doc = response.json()["document"]["document_id"]
            api = origin + "/api/designs/" + doc
            page.goto(origin + "/canvas?document=" + doc, wait_until="networkidle")
            page.get_by_role("button", name="AI 修改", exact=True).click()
            panel = page.get_by_role("complementary", name="AI 修改", exact=True)
            panel.get_by_label("AI 修改需求", exact=True).fill(
                "把标题改为AI 测试标题，活动价字号改为100"
            )
            requests = []

            def lose_ack(route):
                requests.append(route.request.post_data_json)
                if len(requests) == 1:
                    assert route.fetch().status == 202
                    route.abort("failed")
                else:
                    route.continue_()

            page.route("**/agent-runs", lose_ack)
            panel.get_by_role("button", name="使用 Codex 生成建议", exact=True).click()
            expect(panel.get_by_role("button", name="重试原 AI 请求", exact=True)).to_be_visible()
            panel.get_by_role("button", name="重试原 AI 请求", exact=True).click()
            expect(panel.get_by_role("button", name="查看并预览建议", exact=True)).to_be_visible(
                timeout=15000
            )
            assert requests[0]["request_id"] == requests[1]["request_id"]
            page.unroute("**/agent-runs", lose_ack)
            assert page.request.get(api).json()["document"]["revision"] == 1
            panel.get_by_role("button", name="查看并预览建议", exact=True).click()
            proposals = page.get_by_role("complementary", name="修改建议", exact=True)
            proposals.get_by_role("button", name="预览建议", exact=True).click()
            expect(page.locator(".canvas-surface")).to_contain_text("AI 测试标题")
            assert page.request.get(api).json()["document"]["revision"] == 1
            proposals.get_by_role("button", name="应用修改建议", exact=True).click()
            expect(page.locator(".canvas-save-status")).to_have_text("已保存 · 版本 2")
            page.get_by_role("button", name="AI 修改", exact=True).click()
            panel.get_by_label("AI 修改需求", exact=True).fill("hold-task")
            panel.get_by_role("button", name="使用 Codex 生成建议", exact=True).click()
            expect(panel.get_by_role("button", name="停止 AI 任务", exact=True)).to_be_visible()
            panel.get_by_role("button", name="关闭 AI", exact=True).click()
            page.get_by_role("button", name="AI 修改", exact=True).click()
            expect(panel.get_by_role("button", name="停止 AI 任务", exact=True)).to_be_visible()
            panel.get_by_role("button", name="停止 AI 任务", exact=True).click()
            task = panel.get_by_role("region", name="当前 AI 任务", exact=True)
            expect(task.get_by_role("status")).to_contain_text("已停止")
            page.reload(wait_until="networkidle")
            page.get_by_role("button", name="AI 修改", exact=True).click()
            expect(task.get_by_role("status")).to_contain_text("已停止")
            page.set_viewport_size({"width": 390, "height": 844})
            assert not page.evaluate("document.documentElement.scrollWidth > innerWidth")
            page.screenshot(path=str(output / "agent-mobile.png"), full_page=True)
            assert not errors, errors
            print(
                "PASS: AI task submit/ACK-loss/preview/explicit apply/close/reopen/cancel/reload/mobile (CLI stand-in)"
            )
            mobile_page = browser.new_page(
                viewport={"width": 390, "height": 844}, accept_downloads=True
            )
            try:
                mobile_tool_handoff(mobile_page, origin, output)
            finally:
                mobile_page.close()
        finally:
            browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="poster-agent-browser-") as directory:
        root = Path(directory)
        output = Path(tempfile.mkdtemp(prefix="poster-agent-shots-"))
        print("Agent screenshots:", output)
        binary = write_fake_codex(root / "bin")
        with local_backend(root / "server", enable_agent=True, codex_bin=binary) as client:
            run(str(client.base_url).rstrip("/"), output)
