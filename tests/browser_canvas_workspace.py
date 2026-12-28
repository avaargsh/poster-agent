"""Real Chrome acceptance for the independent canvas with disposable design data.

Run without arguments to start an isolated service, or pass an origin and an
optional screenshot directory to test an already isolated service.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from browser_support import chromium_launch_options
from PIL import Image, ImageDraw
from playwright.sync_api import Error, expect, sync_playwright
from server_support import local_backend


@contextmanager
def disposable_server():
    with tempfile.TemporaryDirectory(prefix="poster-canvas-browser-") as directory:
        with local_backend(Path(directory)) as client:
            yield str(client.base_url).rstrip("/")


def product_png():
    image = Image.new("RGBA", (360, 480), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((110, 55, 250, 425), radius=30, fill="#d1e9fa")
    draw.rounded_rectangle((125, 15, 235, 90), radius=15, fill="#6f9cc5")
    draw.rectangle((120, 200, 240, 285), fill="#7399c0")
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def background_recovery(page, origin, document_id, revision, screenshots):
    """Exercise actual Canvas controls with synthetic model responses, not GPU inference."""
    root = f"{origin}/api/designs/{document_id}/revisions/{revision}"
    size = (1024, 1024)
    source = Image.new("RGB", size, "#ffffff")
    source.paste("#102030", (256, 256, 768, 768))
    original_io = io.BytesIO()
    source.save(original_io, format="PNG")
    original = original_io.getvalue()
    mask_image = Image.new("L", size, 255)
    mask_image.paste(0, (254, 254, 770, 770))
    mask_io = io.BytesIO()
    mask_image.save(mask_io, format="PNG")
    mask = mask_io.getvalue()
    candidate_io = io.BytesIO()
    Image.composite(Image.new("RGB", size, "#dbe4da"), source, mask_image).save(
        candidate_io, format="PNG"
    )
    candidate = candidate_io.getvalue()

    def sha(data):
        return hashlib.sha256(data).hexdigest()

    source_headers = {
        "X-Approved-SVG-SHA256": "a" * 64,
        "X-Raster-PNG-SHA256": sha(original),
        "X-Design-Rasterizer": "browser-fixture",
    }
    calls = []
    receipt = {}
    token = "synthetic-reviewer-token-" + "A" * 48
    downloads = []
    application_calls = []
    application_gets = []
    application_denials = []

    def respond(route):
        req = route.request
        assert req.all_headers().get("authorization") == f"Bearer {token}"
        path = urlparse(req.url).path
        calls.append((req.method, path))
        if path.endswith("/approved.png"):
            route.fulfill(content_type="image/png", body=original, headers=source_headers)
        elif path.endswith("/background-mask.png"):
            assert parse_qs(urlparse(req.url).query) == {
                "svg_sha256": ["a" * 64],
                "png_sha256": [sha(original)],
            }
            route.fulfill(
                content_type="image/png",
                body=mask,
                headers={
                    **source_headers,
                    "X-Mask-SHA256": sha(mask),
                    "X-Mask-Editable-Pixels": str(mask_image.histogram()[255]),
                    "X-Design-Release-Ready": "false",
                },
            )
        elif req.method == "POST" and path.endswith("/background-candidates"):
            assert not receipt, "duplicate model execution"
            payload = req.post_data_json
            assert payload["svg_sha256"] == "a" * 64
            assert payload["png_sha256"] == sha(original)
            assert payload["mask_sha256"] == sha(mask)
            assert payload["prompt"] == "Improve background lighting"
            receipt.update(
                document_id=document_id,
                revision=revision,
                operation_id=payload["operation_id"],
                svg_sha256=payload["svg_sha256"],
                png_sha256=payload["png_sha256"],
                mask_sha256=payload["mask_sha256"],
                rasterizer="browser-fixture",
                status="EXECUTED",
                candidate_sha256=sha(candidate),
                requires_human_review=True,
                repair_authorized=False,
                quality_verified=False,
                model_execution_attested=False,
                release_ready=False,
            )
            route.abort("failed")  # The server journal exists, but the ACK is lost.
        elif path.endswith("/apply"):
            assert path.endswith(f"/{receipt['operation_id']}/apply")
            application_calls.append(req.method)
            if req.method == "POST":
                assert application_calls in (["POST"], ["POST", "POST"])
                assert req.post_data_json == {
                    "candidate_sha256": sha(candidate),
                    "confirm": True,
                }
                if not application_denials:
                    application_denials.append(path)
                    route.fulfill(
                        status=403,
                        json={"error": {"code": "MASK_APPLY_DISABLED"}},
                    )
                else:
                    route.abort("failed")
            else:
                assert req.method == "GET"
                assert parse_qs(urlparse(req.url).query) == {
                    "candidate_sha256": [sha(candidate)],
                }
                application_gets.append(path)
                if len(application_gets) == 1:
                    route.fulfill(status=404, json={"detail": "not yet visible"})
                else:
                    route.fulfill(
                        json={
                            "document_id": document_id,
                            "source_revision": revision,
                            "operation_id": receipt["operation_id"],
                            "candidate_sha256": sha(candidate),
                            "command_id": "apply_" + receipt["operation_id"],
                            "applied_revision": revision + 1,
                            "current_revision": revision + 2,
                            "quality_verified": False,
                            "release_ready": False,
                        }
                    )
        elif path.endswith("/candidate.png"):
            assert req.method == "GET"
            assert path.endswith(f"/{receipt['operation_id']}/candidate.png")
            route.fulfill(
                content_type="image/png",
                body=original if not downloads else candidate,
                headers={
                    "X-Candidate-SHA256": sha(candidate),
                    "X-Design-Release-Ready": "false",
                },
            )
            downloads.append(path)
        else:
            assert req.method == "GET"
            assert path.endswith(f"/{receipt['operation_id']}")
            route.fulfill(json=receipt)

    patterns = [
        root + "/approved.png",
        root + "/background-mask.png?*",
        root + "/background-candidates",
        root + "/background-candidates/**",
    ]
    for pattern in patterns:
        page.route(pattern, respond)
    try:
        page.get_by_role("button", name="背景局部修复", exact=True).click()
        panel = page.get_by_role("complementary", name="背景局部修复")
        credential = panel.get_by_label("背景修复审核凭据")
        credential.fill(token)
        panel.get_by_role("button", name="预览背景 Mask").click()
        for name in ("审批原图", "背景修复 Mask"):
            image = panel.get_by_role("img", name=name)
            expect(image).to_be_visible()
            expect(image).to_have_js_property("naturalWidth", 1024)
        panel.get_by_label("背景修复提示词").fill("Improve background lighting")
        panel.get_by_role("button", name="生成修复候选").click()
        expect(panel.get_by_role("alert")).to_contain_text("连接中断")
        expect(panel.get_by_role("button", name="生成修复候选")).to_be_disabled()
        operation_id = receipt["operation_id"]
        expect(panel.get_by_label("背景修复操作 ID")).to_have_value(operation_id)
        tracking_key = f"poster:background-repair:{document_id}:{revision}"
        assert page.evaluate("(key) => sessionStorage.getItem(key)", tracking_key) == operation_id

        page.reload(wait_until="networkidle")
        page.get_by_role("button", name="背景局部修复", exact=True).click()
        expect(panel.get_by_label("背景修复操作 ID")).to_have_value(operation_id)
        expect(credential).to_have_value("")
        expect(panel.get_by_role("button", name="预览背景 Mask")).to_be_disabled()
        credential.fill(token)
        panel.get_by_role("button", name="查询原修复记录").click()
        image = panel.get_by_role("img", name="修复候选（未应用）")
        expect(panel.get_by_role("alert")).to_be_visible()
        expect(image).to_have_count(0)
        expect(panel.get_by_role("button", name="生成修复候选")).to_be_disabled()
        assert len(downloads) == 1
        # A corrupted response is not permission to submit a second execution.
        panel.get_by_role("button", name="查询原修复记录").click()
        expect(image).to_be_visible()
        expect(image).to_have_js_property("naturalWidth", 1024)
        assert len(downloads) == 2
        expect(panel.get_by_role("status")).to_contain_text("EXECUTED")
        assert sum(method == "POST" for method, _ in calls) == 1
        current = page.request.get(f"{origin}/api/designs/{document_id}")
        assert current.ok, current.text()
        assert current.json()["document"]["revision"] == revision
        page.screenshot(path=str(screenshots / "background-recovery.png"), full_page=True)
        page.once("dialog", lambda dialog: dialog.accept())
        panel.get_by_role("button", name="结束本地跟踪").click()
        expect(panel.get_by_label("背景修复操作 ID")).to_have_value("")
        assert page.evaluate("(key) => sessionStorage.getItem(key)", tracking_key) is None
        # Restore the released candidate and exercise the distinct application journal.
        panel.get_by_label("背景修复操作 ID").fill(operation_id)
        panel.get_by_role("button", name="查询原修复记录").click()
        expect(image).to_be_visible()
        apply_button = panel.get_by_role("button", name="确认应用背景候选")
        page.once("dialog", lambda dialog: dialog.dismiss())
        apply_button.click()
        assert application_calls == []
        app_key = f"poster:background-application:v1:{document_id}"
        page.once("dialog", lambda dialog: dialog.accept())
        apply_button.click()
        expect(apply_button).to_be_enabled()
        assert application_calls == ["POST"]
        assert page.evaluate("(key) => sessionStorage.getItem(key)", app_key) is None
        expect(panel.get_by_role("button", name="查询原应用回执")).to_have_count(0)

        page.once("dialog", lambda dialog: dialog.accept())
        apply_button.click()
        expect(panel.get_by_role("button", name="查询原应用回执")).to_be_visible()
        assert application_calls == ["POST", "POST"]
        assert page.evaluate("(key) => JSON.parse(sessionStorage.getItem(key))", app_key) == {
            "document_id": document_id,
            "revision": revision,
            "operation_id": operation_id,
            "candidate_sha256": sha(candidate),
        }

        # Synthetic application outcome; advance the real disposable backend head
        # using ordinary commands, not the actual background application endpoint.
        # Repository/HTTP application behavior is tested separately.
        for number in range(2):
            advance = page.request.post(
                f"{origin}/api/designs/{document_id}/commands",
                data={
                    "command_id": str(uuid4()),
                    "expected_revision": revision + number,
                    "actor": "user",
                    "operations": [
                        {"op": "set_text", "node_id": "title", "text": f"回执测试 {number}"}
                    ],
                },
            )
            assert advance.ok, advance.text()
        page.reload(wait_until="networkidle")
        expect(page.locator(".canvas-save-status")).to_contain_text(f"版本 {revision + 2}")
        page.get_by_role("button", name="背景局部修复", exact=True).click()
        expect(credential).to_have_value("")
        expect(panel.get_by_role("button", name="预览背景 Mask")).to_be_disabled()
        credential.fill(token)
        recover = panel.get_by_role("button", name="查询原应用回执")
        recover.click()
        expect(recover).to_be_enabled()
        assert application_calls == ["POST", "POST", "GET"]
        assert page.evaluate("(key) => sessionStorage.getItem(key)", app_key) is not None
        recover.click()
        expect(panel).to_have_count(0)
        expect(page.locator(".canvas-save-status")).to_contain_text(f"版本 {revision + 2}")
        assert application_calls == ["POST", "POST", "GET", "GET"]
        assert page.evaluate("(key) => sessionStorage.getItem(key)", app_key) is None
        page.screenshot(
            path=str(screenshots / "background-application-recovery.png"), full_page=True
        )
    finally:
        for pattern in patterns:
            page.unroute(pattern, respond)


def repair_session_evidence(page, origin, document_id, revision, screenshots):
    """Check the compiled repair panel with synthetic advisory session responses."""
    session_id = "repair_" + "a" * 32
    before = {"revision": revision - 1, "operation_id": "vlm_" + "b" * 32}
    after = {"revision": revision, "operation_id": "vlm_" + "c" * 32}
    token = "synthetic-reviewer-token-" + "B" * 48
    flags = {
        "requires_human_review": True,
        "model_execution_attested": False,
        "quality_verified": False,
        "repair_authorized": False,
        "release_ready": False,
    }
    proof = {
        "document_id": document_id,
        "source_revision": revision - 1,
        "applied_revision": revision,
        "operation_id": "mask_" + "d" * 32,
        "source_approval_id": "approval-source",
        "result_approval_id": "approval-result",
        "source_png_sha256": "a" * 64,
        "result_png_sha256": "b" * 64,
        "rasterizer": "cairosvg/2.9.1",
    }
    comparison = {
        "schema_version": 1,
        "before_operation_id": before["operation_id"],
        "after_operation_id": after["operation_id"],
        "before_revision": revision - 1,
        "after_revision": revision,
        "trend": "IMPROVED",
        "reason": None,
        "next_action": "REVIEW_NEXT_PROPOSAL",
        "background_transition": proof,
        **flags,
    }
    report = {
        "schema_version": 1,
        "document_id": document_id,
        "session_id": session_id,
        "baseline_revision": revision - 1,
        "current_revision": revision,
        "version": 2,
        "max_rounds": 2,
        "remaining_rounds": 1,
        "current_head": True,
        "state": "OPEN",
        "next_action": "REVIEW_NEXT_PROPOSAL",
        "reason": None,
        "runs": [before, after],
        "comparisons": [comparison],
        **flags,
    }
    invalid = {
        **report,
        "comparisons": [
            {**comparison, "background_transition": {**proof, "applied_revision": revision + 1}}
        ],
    }
    stopped = {
        **report,
        "state": "REVIEW_REQUIRED",
        "next_action": "MANUAL_REVIEW",
        "reason": "SOURCE_CONTEXT_CHANGED",
        "comparisons": [
            {
                key: value
                for key, value in {
                    **comparison,
                    "trend": "INCOMPARABLE",
                    "reason": "SOURCE_CONTEXT_CHANGED",
                    "next_action": "MANUAL_REVIEW",
                }.items()
                if key != "background_transition"
            }
        ],
    }
    responses = [report, invalid, stopped]
    calls = []
    pattern = f"{origin}/api/designs/{document_id}/repair-sessions/{session_id}"

    def respond(route):
        assert route.request.method == "GET"
        assert route.request.all_headers().get("authorization") == f"Bearer {token}"
        calls.append(route.request.method)
        route.fulfill(json=responses.pop(0))

    page.route(pattern, respond)
    try:
        page.get_by_role("button", name="视觉修复", exact=True).click()
        panel = page.get_by_role("complementary", name="视觉修复")
        panel.get_by_label("视觉修复审核凭据").fill(token)
        panel.get_by_label("修复会话 ID").fill(session_id)
        read = panel.get_by_role("button", name="读取会话", exact=True)
        read.click()
        expect(panel.get_by_role("heading", name="复验观察趋势")).to_be_visible()
        expect(panel.get_by_text("观察结果改善", exact=False)).to_be_visible()
        expect(
            panel.get_by_text("仅比较模型报告的发现数量，不代表质量通过或允许发布。")
        ).to_be_visible()
        evidence = panel.get_by_text("已记录的背景变更证据", exact=True)
        evidence.click()
        expect(panel.get_by_text(proof["operation_id"], exact=False)).to_be_visible()
        expect(panel.get_by_text(proof["result_png_sha256"], exact=False)).to_be_visible()
        page.screenshot(path=str(screenshots / "repair-session-evidence.png"), full_page=True)
        read.click()
        expect(panel.get_by_role("alert")).to_contain_text("修复会话或检测记录不一致")
        expect(evidence).to_have_count(0)
        expect(panel.get_by_role("heading", name="复验观察趋势")).to_have_count(0)
        read.click()
        expect(panel.get_by_text("复核原因：模型或渲染环境已变化", exact=True)).to_be_visible()
        expect(panel.get_by_text("不可比较", exact=False)).to_be_visible()
        expect(panel.get_by_role("button", name="追加当前版本复验")).to_be_disabled()
        expect(evidence).to_have_count(0)
        assert calls == ["GET", "GET", "GET"] and not responses
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            "repair session panel overflows on mobile"
        )
        page.screenshot(path=str(screenshots / "repair-session-stopped.png"), full_page=True)
        panel.get_by_role("button", name="返回属性").click()
        page.set_viewport_size({"width": 1440, "height": 1000})
        print("PASS: repair session trend/evidence/malformed response/manual stop/GET-only/mobile")
    finally:
        page.unroute(pattern, respond)


def draft_navigation_guard(page, origin: str, product: bytes):
    """Cancelling navigation must preserve unsaved properties and avoid a request."""
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def create(title):
        response = page.request.post(
            origin + "/api/designs",
            multipart={
                "title": title,
                "price": "99.90",
                "product": {
                    "name": "synthetic.png",
                    "mimeType": "image/png",
                    "buffer": product,
                },
            },
        )
        assert response.ok, response.text()
        return response.json()["document"]["document_id"]

    first = create("草稿守护原设计")
    second = create("草稿守护目标设计")
    page.goto(f"{origin}/canvas?document={second}", wait_until="networkidle")
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(second)
    page.goto(f"{origin}/canvas?document={first}", wait_until="networkidle")
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(first)
    title = page.get_by_label("图层文案", exact=True)
    title.fill("不要丢失的未保存文案")
    expect(page.locator(".canvas-save-status")).to_contain_text("有未保存的属性修改")
    dialogs = []
    requests = []
    accept = False

    def decide(dialog):
        dialogs.append(dialog.message)
        assert dialog.type == "confirm"
        if accept:
            dialog.accept()
        else:
            dialog.dismiss()

    def track(request):
        path = urlparse(request.url).path
        if (request.method == "GET" and path == f"/api/designs/{second}") or (
            request.method == "POST" and path == "/api/designs"
        ):
            requests.append((request.method, path))

    page.on("dialog", decide)
    page.on("request", track)

    def cancel(action):
        before = len(dialogs)
        with page.expect_event("dialog", timeout=5000):
            action()
        assert len(dialogs) == before + 1, "navigation skipped the discard confirmation"
        assert "未保存" in dialogs[-1]
        expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(first)
        expect(title).to_have_value("不要丢失的未保存文案")
        expect(page.locator(".canvas-save-status")).to_contain_text("有未保存的属性修改")
        assert parse_qs(urlparse(page.url).query)["document"] == [first]
        assert not requests, requests

    page.get_by_text("打开已有设计", exact=True).click()
    page.get_by_label("打开设计 ID", exact=True).fill(second)
    cancel(lambda: page.get_by_role("button", name="打开设计", exact=True).click())
    cancel(
        lambda: (
            page.locator(".canvas-recent").get_by_role("button", name="草稿守护目标设计").click()
        )
    )
    cancel(
        lambda: (
            page.get_by_role("region", name="设计库")
            .get_by_role("button", name="草稿守护目标设计")
            .click()
        )
    )

    page.locator(".canvas-create summary").click()
    page.get_by_label("商品图片", exact=True).set_input_files(
        {"name": "synthetic.png", "mimeType": "image/png", "buffer": product}
    )
    page.get_by_label("新设计主标题", exact=True).fill("取消的创建")
    page.get_by_label("新设计活动价", exact=True).fill("99.90")
    cancel(lambda: page.get_by_role("button", name="创建画布", exact=True).click())
    expect(page.get_by_label("新设计主标题", exact=True)).to_have_value("取消的创建")

    # A real same-document Back traversal must keep the active URL when cancelled.
    page.evaluate(
        "([target, active]) => { history.replaceState(null, '', '/canvas?document=' + target);"
        " history.pushState(null, '', '/canvas?document=' + active); }",
        [second, first],
    )
    cancel(lambda: page.go_back(wait_until="commit"))

    accept = True
    # Confirmation is not destructive until the target is loaded successfully.
    pattern = f"**/api/designs/{second}"
    page.route(pattern, lambda route: route.abort("failed"))
    page.get_by_role("button", name="打开设计", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("连接中断")
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(first)
    expect(title).to_have_value("不要丢失的未保存文案")
    expect(page.locator(".canvas-save-status")).to_contain_text("有未保存的属性修改")
    assert parse_qs(urlparse(page.url).query)["document"] == [first]
    page.unroute(pattern)
    page.get_by_role("button", name="打开设计", exact=True).click()
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(second)
    expect(page.locator(".canvas-save-status")).to_have_text("已保存 · 版本 1")
    expect(title).to_have_value("草稿守护目标设计")
    assert requests == [("GET", f"/api/designs/{second}")] * 2, requests
    response = page.request.get(f"{origin}/api/designs/{first}")
    assert response.ok
    assert response.json()["document"]["revision"] == 1
    before = len(dialogs)
    page.locator(".canvas-recent").get_by_role("button", name="草稿守护原设计").click()
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(first)
    expect(title).to_have_value("草稿守护原设计")
    assert len(dialogs) == before, "clean navigation should not prompt"

    title.fill("创建前的未保存文案")
    expect(page.locator(".canvas-save-status")).to_contain_text("有未保存的属性修改")
    if not page.locator(".canvas-create").evaluate("element => element.open"):
        page.locator(".canvas-create summary").click()
    page.get_by_label("商品图片", exact=True).set_input_files(
        {"name": "synthetic.png", "mimeType": "image/png", "buffer": product}
    )
    page.get_by_label("新设计主标题", exact=True).fill("确认新建的设计")
    page.get_by_label("新设计活动价", exact=True).fill("99.90")
    page.get_by_role("button", name="创建画布", exact=True).click()
    expect(page.locator(".canvas-save-status")).to_have_text("已保存 · 版本 1")
    expect(title).to_have_value("确认新建的设计")
    assert parse_qs(urlparse(page.url).query)["document"][0] not in {first, second}
    assert len(dialogs) == before + 1
    assert requests[-1] == ("POST", "/api/designs")
    assert not errors, errors
    print(
        "PASS: draft navigation confirmation, cancel preserves draft and URL, confirm opens target"
    )


def mobile_preview_handoff(page, origin: str, product: bytes, screenshots: Path):
    """On stacked layouts, explicit successful navigation reveals the result, not the form."""
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(origin + "/canvas", wait_until="networkidle")
    stage = page.get_by_role("region", name="设计预览", exact=True)

    def revealed():
        expect(page.locator(".canvas-save-status")).to_have_text("已保存 · 版本 1")
        expect(page.locator(".canvas-surface > svg")).to_be_visible()
        expect(stage).to_be_focused()
        assert page.locator(".canvas-paper").evaluate(
            """paper => {
                const rect = paper.getBoundingClientRect();
                return rect.top >= -1 && rect.bottom <= innerHeight + 1
                    && rect.left >= -1 && rect.right <= innerWidth + 1;
            }"""
        ), "the complete fitted poster must be in the mobile viewport"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.locator(".canvas-history-actions button").evaluate_all(
            "buttons => buttons.every(button => getComputedStyle(button).whiteSpace === 'nowrap')"
        ), "action labels must not wrap into vertical text"

    def create(title):
        if not page.locator(".canvas-create").evaluate("element => element.open"):
            page.locator(".canvas-create summary").click()
        page.get_by_label("商品图片", exact=True).set_input_files(
            {"name": "synthetic.png", "mimeType": "image/png", "buffer": product}
        )
        page.get_by_label("新设计主标题", exact=True).fill(title)
        page.get_by_label("新设计活动价", exact=True).fill("99.90")
        page.get_by_role("button", name="创建画布", exact=True).click()
        revealed()
        return page.get_by_label("当前设计 ID", exact=True).input_value()

    first = create("手机首次创建")
    page.screenshot(path=str(screenshots / "mobile-preview-created.png"))
    second = create("手机再次创建")
    assert first != second

    page.get_by_text("打开已有设计", exact=True).click()
    page.get_by_label("打开设计 ID", exact=True).fill(first)
    page.get_by_role("button", name="打开设计", exact=True).click()
    revealed()
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(first)

    page.locator(".canvas-recent").get_by_role("button", name="手机再次创建").click()
    revealed()
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(second)

    library = page.get_by_role("region", name="设计库")
    library.get_by_role("button", name="手机首次创建").click()
    revealed()
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(first)

    # Repeat the handoff on the smallest supported width and at the stacked
    # layout breakpoint, without changing the saved document.
    for width, target, expected_id in (
        (320, "手机再次创建", second),
        (520, "手机首次创建", first),
    ):
        page.set_viewport_size({"width": width, "height": 844})
        library.get_by_role("button", name=target).click()
        revealed()
        expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(expected_id)
    page.set_viewport_size({"width": 390, "height": 844})

    # A failed preview must leave the recovery alert available; successful retry
    # reveals the saved design without an additional creation or edit.
    pattern = f"**/api/designs/{second}/revisions/1/preview.svg"
    page.route(pattern, lambda route: route.abort("failed"))
    library.get_by_role("button", name="手机再次创建").click()
    expect(page.get_by_role("alert")).to_contain_text("预览加载失败")
    expect(stage).not_to_be_focused()
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(second)
    page.unroute(pattern)
    page.get_by_role("button", name="重试预览").click()
    revealed()

    # Ordinary edits must not scroll the user away from the inspector.
    page.get_by_label("图层文案", exact=True).fill("编辑后不跳转")
    page.get_by_role("button", name="保存修改", exact=True).click()
    expect(page.locator(".canvas-save-status")).to_have_text("已保存 · 版本 2")
    expect(stage).not_to_be_focused()
    expect(page.get_by_label("图层文案", exact=True)).to_be_in_viewport()

    # Failed open and cancelled dirty navigation do not reveal another design.
    page.get_by_label("图层文案", exact=True).fill("保留未保存修改")
    page.once("dialog", lambda dialog: dialog.dismiss())
    library.get_by_role("button", name="手机首次创建").click()
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(second)
    expect(page.get_by_label("图层文案", exact=True)).to_have_value("保留未保存修改")
    expect(stage).not_to_be_focused()
    page.once("dialog", lambda dialog: dialog.accept())
    pattern = f"**/api/designs/{first}"
    page.route(pattern, lambda route: route.abort("failed"))
    library.get_by_role("button", name="手机首次创建").click()
    expect(page.get_by_role("alert")).to_contain_text("连接中断")
    expect(page.get_by_label("图层文案", exact=True)).to_have_value("保留未保存修改")
    expect(stage).not_to_be_focused()
    page.unroute(pattern)

    # Desktop already places the canvas alongside the form: no forced focus.
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.once("dialog", lambda dialog: dialog.accept())
    library.get_by_role("button", name="手机首次创建").click()
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(first)
    expect(page.locator(".canvas-surface > svg")).to_be_visible()
    expect(stage).not_to_be_focused()
    # Deep links and browser history loads retain normal browser focus/scroll behavior.
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{origin}/canvas?document={second}", wait_until="networkidle")
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(second)
    expect(stage).not_to_be_focused()
    page.evaluate(
        "([target, active]) => { history.replaceState(null, '', '/canvas?document=' + target);"
        " history.pushState(null, '', '/canvas?document=' + active); }",
        [first, second],
    )
    page.go_back(wait_until="commit")
    expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(first)
    expect(stage).not_to_be_focused()
    assert not errors, errors
    print(
        "PASS: mobile preview handoff/create/open/retry, no focus steal on edit/failure/cancel/desktop"
    )


def run(origin: str, screenshots: Path):
    screenshots.mkdir(parents=True, exist_ok=True)
    print(f"Canvas screenshots: {screenshots}", flush=True)
    product = product_png()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, **chromium_launch_options())
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(origin + "/canvas", wait_until="networkidle")
            expect(page.get_by_role("heading", name="图层画布")).to_be_visible()
            page.screenshot(path=str(screenshots / "empty.png"), full_page=True)
            page.get_by_label("商品图片", exact=True).set_input_files(
                {"name": "synthetic.png", "mimeType": "image/png", "buffer": product}
            )
            page.get_by_label("新设计主标题", exact=True).fill("夏日清凉特惠")
            page.get_by_label("新设计活动价", exact=True).fill("99.90")
            page.get_by_label("新设计按钮文案", exact=True).fill("立即选购")
            page.get_by_role("button", name="创建画布", exact=True).click()
            expect(page.locator(".canvas-save-status")).to_have_text("已保存 · 版本 1")
            document_id = parse_qs(urlparse(page.url).query)["document"][0]
            endpoint = origin + "/api/designs/" + document_id

            def current():
                response = page.request.get(endpoint)
                assert response.ok, response.text()
                return response.json()["document"]

            def saved(revision):
                expect(page.locator(".canvas-save-status")).to_have_text(
                    f"已保存 · 版本 {revision}", timeout=15000
                )
                expect(page.locator(".canvas-surface > svg")).to_be_visible()

            def node(role):
                return next(item for item in current()["nodes"] if item["role"] == role)

            page.get_by_role("button", name="选择主标题图层", exact=True).click()
            page.get_by_label("图层文案", exact=True).fill("清凉一夏 新品上市")
            page.get_by_role("button", name="保存修改", exact=True).click()
            saved(2)
            assert "".join(line["text"] for line in node("title")["lines"]) == "清凉一夏 新品上市"

            page.get_by_role("button", name="选择活动价图层", exact=True).click()
            page.get_by_label("活动价", exact=True).fill("88.80")
            page.get_by_role("button", name="保存修改", exact=True).click()
            saved(3)
            assert current()["facts"]["price"] == "88.80"
            page.get_by_role("button", name="撤销修改", exact=True).click()
            saved(4)
            assert current()["facts"]["price"] == "99.90"
            page.get_by_role("button", name="重做修改", exact=True).click()
            saved(5)
            assert current()["facts"]["price"] == "88.80"

            page.get_by_role("button", name="选择商品图层", exact=True).click()
            before = node("product")
            target = page.locator('g[data-node-id="product"]')
            box = target.bounding_box()
            assert box
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            page.mouse.down()
            page.mouse.move(
                box["x"] + box["width"] / 2 + 35, box["y"] + box["height"] / 2 + 20, steps=5
            )
            page.mouse.up()
            saved(6)
            assert node("product")["x"] > before["x"]
            assert node("product")["y"] > before["y"]

            # Escape cancels a drag without creating another revision.
            box = target.bounding_box()
            assert box
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            page.mouse.down()
            page.mouse.move(box["x"] + box["width"] / 2 + 20, box["y"] + box["height"] / 2)
            page.keyboard.press("Escape")
            page.mouse.up()
            assert current()["revision"] == 6

            page.get_by_role("button", name="锁定图层", exact=True).click()
            saved(7)
            expect(page.get_by_label("图层 X", exact=True)).to_be_disabled()
            assert node("product")["locked"] is True
            page.get_by_role("button", name="解锁图层", exact=True).click()
            saved(8)
            previous_index = next(
                index
                for index, item in enumerate(current()["nodes"])
                if item["node_id"] == "product"
            )
            page.get_by_role("button", name="上移一层", exact=True).click()
            saved(9)
            assert current()["nodes"][previous_index + 1]["node_id"] == "product"
            page.reload(wait_until="networkidle")
            saved(9)
            assert page.get_by_label("当前设计 ID", exact=True).input_value() == document_id
            paper_box = page.locator(".canvas-paper").bounding_box()
            viewport_box = page.locator(".canvas-scrollport").bounding_box()
            assert paper_box and viewport_box
            assert (
                paper_box["y"] + paper_box["height"] <= viewport_box["y"] + viewport_box["height"]
            )
            page.screenshot(path=str(screenshots / "desktop.png"), full_page=True)

            # An external edit must conflict with the still-open local version.
            page.get_by_role("button", name="选择主标题图层", exact=True).click()
            page.get_by_label("图层文案", exact=True).fill("这页尚未保存的文案")
            external = page.request.post(
                endpoint + "/commands",
                data={
                    "command_id": str(uuid4()),
                    "expected_revision": 9,
                    "actor": "user",
                    "operations": [
                        {"op": "set_text", "node_id": "title", "text": "另一页面更新的文案"}
                    ],
                },
            )
            assert external.ok, external.text()
            page.get_by_role("button", name="保存修改", exact=True).click()
            expect(page.get_by_role("alert")).to_contain_text("其他页面更新")
            expect(page.get_by_label("图层文案", exact=True)).to_have_value("这页尚未保存的文案")
            page.get_by_role("button", name="放弃草稿并载入最新版本", exact=True).click()
            saved(10)
            expect(page.get_by_label("图层文案", exact=True)).to_have_value("另一页面更新的文案")

            # Commit once but drop the response. The explicit retry uses the same receipt.
            requests = []

            def lose_first_ack(route):
                requests.append(route.request.post_data_json)
                if len(requests) == 1:
                    response = route.fetch()
                    assert response.ok
                    route.abort("failed")
                else:
                    route.continue_()

            page.route("**/api/designs/*/commands", lose_first_ack)
            page.get_by_label("图层文案", exact=True).fill("保留相同保存请求")
            page.get_by_role("button", name="保存修改", exact=True).click()
            expect(page.get_by_role("alert")).to_contain_text("保存结果待确认")
            assert len(requests) == 1
            assert current()["revision"] == 11
            # A pending save receipt must not be discarded by a history traversal.
            target_id = "design_" + uuid4().hex
            navigation_requests = []
            pattern = f"**/api/designs/{target_id}"

            def unexpected_open(route):
                navigation_requests.append(route.request.url)
                route.abort("failed")

            page.route(pattern, unexpected_open)
            page.evaluate(
                "id => { history.pushState(null, '', '/canvas?document=' + id);"
                " dispatchEvent(new PopStateEvent('popstate')); }",
                target_id,
            )
            assert parse_qs(urlparse(page.url).query)["document"] == [document_id]
            expect(page.locator(".canvas-save-status")).to_have_text("保存待核对")
            assert not navigation_requests
            page.unroute(pattern, unexpected_open)
            page.get_by_role("button", name="重试原保存请求", exact=True).click()
            saved(11)
            assert len(requests) == 2
            assert requests[0]["command_id"] == requests[1]["command_id"]
            assert current()["revision"] == 11
            page.unroute("**/api/designs/*/commands", lose_first_ack)

            # A definitive validation response must clear an uncertain receipt.
            rejected_requests = []

            def lose_rejection(route):
                rejected_requests.append(route.request.post_data_json)
                if len(rejected_requests) == 1:
                    response = route.fetch()
                    assert response.status == 422
                    route.abort("failed")
                else:
                    route.continue_()

            page.route("**/api/designs/*/commands", lose_rejection)
            page.get_by_label("图层文案", exact=True).fill("不支持的\n换行")
            page.get_by_role("button", name="保存修改", exact=True).click()
            expect(page.get_by_role("alert")).to_contain_text("保存结果待确认")
            page.get_by_role("button", name="重试原保存请求", exact=True).click()
            expect(page.get_by_role("alert")).to_contain_text("422")
            expect(page.get_by_role("button", name="重试原保存请求", exact=True)).to_have_count(0)
            expect(page.get_by_label("图层文案", exact=True)).to_be_enabled()
            assert current()["revision"] == 11
            page.unroute("**/api/designs/*/commands", lose_rejection)
            page.get_by_label("图层文案", exact=True).fill("可以继续保存")
            page.get_by_role("button", name="保存修改", exact=True).click()
            saved(12)

            # An unrelated command must preserve unsaved inspector fields.
            draft_copy = "尚未保存的文案继续保留"
            page.get_by_label("图层文案", exact=True).fill(draft_copy)
            page.get_by_role("button", name="下移一层", exact=True).click()
            expect(page.locator(".canvas-save-status")).to_contain_text("版本 13")
            expect(page.get_by_label("图层文案", exact=True)).to_have_value(draft_copy)
            assert "".join(line["text"] for line in node("title")["lines"]) == "可以继续保存"
            old_x = node("title")["x"]
            title_box = page.locator('g[data-node-id="title"]').bounding_box()
            assert title_box
            page.mouse.move(title_box["x"] + 10, title_box["y"] + title_box["height"] / 2)
            page.mouse.down()
            page.mouse.move(title_box["x"] + 30, title_box["y"] + title_box["height"] / 2, steps=3)
            page.mouse.up()
            expect(page.locator(".canvas-save-status")).to_contain_text("版本 14")
            moved_x = node("title")["x"]
            assert moved_x > old_x
            expect(page.get_by_label("图层 X", exact=True)).to_have_value(str(int(moved_x)))
            expect(page.get_by_label("图层文案", exact=True)).to_have_value(draft_copy)
            page.get_by_role("button", name="选择活动价图层", exact=True).click()
            page.get_by_role("button", name="选择主标题图层", exact=True).click()
            expect(page.get_by_label("图层文案", exact=True)).to_have_value(draft_copy)
            page.get_by_role("button", name="保存修改", exact=True).click()
            saved(15)
            assert node("title")["x"] == moved_x
            assert "".join(line["text"] for line in node("title")["lines"]) == draft_copy
            page.get_by_label("图层文案", exact=True).press("ArrowLeft")
            assert current()["revision"] == 15
            page.locator(".canvas-surface").focus()
            page.keyboard.press("Shift+ArrowRight")
            saved(16)
            assert node("title")["x"] == moved_x + 10

            previous_zoom = int(page.locator(".canvas-zoom output").inner_text().rstrip("%"))
            page.get_by_role("button", name="放大画布", exact=True).click()
            expect(page.locator(".canvas-zoom output")).to_have_text(
                f"{min(200, previous_zoom + 25)}%"
            )
            assert current()["revision"] == 16
            page.get_by_role("button", name="适应窗口", exact=True).click()

            # Delayed reads cannot replace a subsequently opened project.
            def another(title):
                response = page.request.post(
                    origin + "/api/designs",
                    multipart={
                        "title": title,
                        "price": "99.90",
                        "product": {
                            "name": "synthetic.png",
                            "mimeType": "image/png",
                            "buffer": product,
                        },
                    },
                )
                assert response.ok, response.text()
                return response.json()

            old = another("较慢的设计")
            new = another("稍后打开的设计")
            held = []
            old_id = old["document"]["document_id"]
            new_id = new["document"]["document_id"]
            page.route(f"**/api/designs/{old_id}", lambda route: held.append(route))
            page.get_by_text("打开已有设计", exact=True).click()
            page.get_by_label("打开设计 ID", exact=True).fill(old_id)
            page.get_by_role("button", name="打开设计", exact=True).click()
            page.wait_for_function(
                "document.querySelector('.canvas-save-status').textContent.includes('正在载入')"
            )
            assert len(held) == 1
            page.evaluate(
                "id => { history.pushState(null, '', '/canvas?document=' + id); dispatchEvent(new PopStateEvent('popstate')); }",
                new_id,
            )
            expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(new_id)
            saved(1)
            for route in held:
                try:
                    route.fulfill(status=200, content_type="application/json", body=json.dumps(old))
                except Error:
                    pass  # The superseded browser request may already be aborted.
            expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(new_id)

            # A failed open leaves the current project visible and can be retried.
            page.context.set_offline(True)
            page.get_by_label("打开设计 ID", exact=True).fill(document_id)
            page.get_by_role("button", name="打开设计", exact=True).click()
            expect(page.get_by_role("alert")).to_contain_text("连接中断")
            expect(page.get_by_label("当前设计 ID", exact=True)).to_have_value(new_id)
            page.context.set_offline(False)
            page.get_by_role("button", name="打开设计", exact=True).click()
            saved(16)

            background_recovery(page, origin, document_id, 16, screenshots)
            repair_session_evidence(page, origin, document_id, 18, screenshots)

            page.set_viewport_size({"width": 390, "height": 844})
            expect(page.get_by_role("link", name="返回工作台", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
                "mobile page overflows"
            )
            page.screenshot(path=str(screenshots / "mobile.png"), full_page=True)
            assert not errors, errors
            print(
                "PASS: canvas create/edit/drag/cancel/lock/order/undo/redo/reload/conflict/ACK-loss/stale-read/offline/mobile"
            )
            guard_page = browser.new_page(viewport={"width": 1440, "height": 1000})
            try:
                draft_navigation_guard(guard_page, origin, product)
            finally:
                guard_page.close()
            mobile_page = browser.new_page(viewport={"width": 390, "height": 844})
            try:
                mobile_preview_handoff(mobile_page, origin, product, screenshots)
            finally:
                mobile_page.close()
        finally:
            browser.close()


if __name__ == "__main__":
    if len(sys.argv) > 2:
        output = Path(sys.argv[2])
    elif screenshot_dir := os.environ.get("POSTER_CANVAS_SCREENSHOT_DIR"):
        output = Path(screenshot_dir)
    else:
        output = Path(tempfile.mkdtemp(prefix="poster-canvas-shots-"))
    if len(sys.argv) > 1:
        run(sys.argv[1].rstrip("/"), output)
    else:
        with disposable_server() as origin:
            run(origin, output)
