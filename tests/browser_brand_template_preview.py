"""Real Noto PNG previews and trusted V3 storage across six templates."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import sqlite3
import tempfile
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from browser_canvas_workspace import product_png
from browser_support import (
    capture_template_preview_bodies,
    chromium_launch_options,
    template_preview_body,
)
from PIL import Image
from playwright.sync_api import expect, sync_playwright
from server_support import local_backend

from app.designs.brand_registry import BrandRegistry, load_brand_registry
from app.designs.commands import CommandBatch, RestoreRevision, SetText
from app.designs.errors import NotFoundError, RevisionConflictError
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
    browser_saved = {}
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
            capture_template_preview_bodies(page)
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
                raw = template_preview_body(page, response)
                assert response.headers["x-preview-png-sha256"] == hashlib.sha256(raw).hexdigest()
                with Image.open(BytesIO(raw)) as raster:
                    assert raster.size == (pin["width"], pin["height"])
                    assert raster.getpixel((0, 0)) == (11, 31, 58, 255)
                expect(image).to_be_visible()
                assert image.evaluate(
                    "async img => { await img.decode(); return [img.naturalWidth, img.naturalHeight]; }"
                ) == [pin["width"], pin["height"]]
                expect(panel.get_by_text("品牌 PNG 候选 · 未保存、未审批")).to_be_visible()
                initial_payload = response.request.post_data_json
                initial_receipt = response.headers["x-preview-candidate-sha256"]
                title.fill("合成商品升级款")
                with page.expect_response(
                    origin + catalog_url + "/" + pin["template_id"] + "/brand-preview.png"
                ) as seen:
                    submit.click()
                edited_response = seen.value
                assert edited_response.status == 200
                edited_png = template_preview_body(page, edited_response)
                assert edited_png != raw
                accepted.append(
                    (
                        pin,
                        initial_payload,
                        initial_receipt,
                        raw,
                        edited_png,
                        edited_response.headers["x-preview-candidate-sha256"],
                    )
                )
                title.fill("合成商品新品")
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
            save = panel.get_by_role("button", name="确认保存此品牌候选", exact=True)
            expect(save).to_have_count(0)
            assert asset_snapshot() == before_assets
            print("PASS: six real Noto branded PNG previews, exact pins, explicit default switch")

            # Confirm the exact original preview in the real shipped Canvas, then
            # read its persisted PNG before the client presents saved status.
            brand_picker.select_option(label="synthetic-summer v1")
            for pin, payload, receipt, raw, _, _ in accepted:
                picker.select_option(pin["template_id"])
                with page.expect_response(
                    origin + catalog_url + "/" + pin["template_id"] + "/brand-preview.png"
                ) as seen:
                    submit.click()
                assert seen.value.status == 200
                assert template_preview_body(page, seen.value) == raw
                assert seen.value.headers["x-preview-candidate-sha256"] == receipt
                expect(save).to_be_visible()
                confirm_url = origin + catalog_url + "/" + pin["template_id"] + "/confirm"
                with (
                    page.expect_response(confirm_url) as confirmed,
                    page.expect_response(
                        lambda response: (
                            "/api/design-candidates/" in response.url
                            and response.url.endswith("/revisions/1/preview.png")
                        )
                    ) as persisted,
                ):
                    save.click()
                assert confirmed.value.status == 201, confirmed.value.text()
                assert confirmed.value.request.post_data_json == (
                    payload | {"expected_preview_sha256": receipt}
                )
                envelope = confirmed.value.json()
                candidate_id = envelope["document"]["document_id"]
                assert envelope["candidate_status"] == "persisted_unapproved"
                assert envelope["release_ready"] is False
                assert (
                    persisted.value.status == 200
                    and template_preview_body(page, persisted.value) == raw
                )
                assert persisted.value.headers["x-design-release-ready"] == "false"
                expect(panel.get_by_text("品牌 PNG 候选 · 已保存、未审批")).to_be_visible()
                expect(panel.get_by_text("候选已保存（未审批）：", exact=False)).to_contain_text(
                    candidate_id
                )
                expect(save).to_have_count(0)
                assert client.get("/api/designs/" + candidate_id).status_code == 404
                browser_saved[pin["template_id"]] = candidate_id
                if pin == pins[0]:
                    candidate_url = origin + "/api/design-candidates/" + candidate_id
                    candidate_panel = panel.locator(".canvas-v3-candidate")
                    expect(candidate_panel).to_be_visible()
                    expect(candidate_panel.get_by_text("当前候选版本 1 · 未审批")).to_be_visible()
                    # The inline editor must fit the library, including the long PNG digest.
                    bounds = candidate_panel.bounding_box()
                    library = page.locator(".canvas-layout > .canvas-library").bounding_box()
                    assert bounds is not None and library is not None
                    assert bounds["x"] >= library["x"]
                    assert bounds["x"] + bounds["width"] <= library["x"] + library["width"]
                    edit_title = candidate_panel.get_by_label("标题文案", exact=True)
                    edit_title.fill("V3 界面编辑标题")
                    with (
                        page.expect_response(candidate_url + "/commands") as edited,
                        page.expect_response(
                            candidate_url + "/revisions/2/preview.png"
                        ) as edited_png,
                    ):
                        candidate_panel.get_by_role(
                            "button", name="保存为新版本", exact=True
                        ).click()
                    assert edited.value.status == 200, edited.value.text()
                    command_body = edited.value.request.post_data_json
                    assert command_body["expected_revision"] == 1
                    assert command_body["actor"] == "user"
                    saved_document = client.get(candidate_url).json()["document"]
                    title_node_id = next(
                        node["node_id"]
                        for node in saved_document["nodes"]
                        if node["role"] == "title"
                    )
                    assert command_body["operations"] == [
                        {
                            "op": "set_text",
                            "node_id": title_node_id,
                            "text": "V3 界面编辑标题",
                        }
                    ]
                    assert edited_png.value.status == 200
                    assert edited_png.value.headers["x-design-revision"] == "2"
                    expect(candidate_panel.get_by_text("当前候选版本 2 · 未审批")).to_be_visible()
                    previous_url = candidate_url + "/revisions/1/preview.png"
                    # Navigation can leave a canceled automatic preview in this queue.
                    page.evaluate("url => window.posterPreviewBodies.delete(url)", previous_url)
                    with page.expect_response(previous_url) as old_png:
                        candidate_panel.get_by_role("button", name=re.compile("版本 1")).click()
                    assert (
                        old_png.value.status == 200
                        and template_preview_body(page, old_png.value) == raw
                    )
                    with (
                        page.expect_response(candidate_url + "/commands") as restored,
                        page.expect_response(
                            candidate_url + "/revisions/3/preview.png"
                        ) as restored_png,
                    ):
                        candidate_panel.get_by_role(
                            "button", name="恢复为新版本", exact=True
                        ).click()
                    assert restored.value.status == 200
                    assert restored.value.request.post_data_json["expected_revision"] == 2
                    assert restored.value.request.post_data_json["operations"] == [
                        {"op": "restore_revision", "revision": 1}
                    ]
                    assert restored_png.value.status == 200
                    assert template_preview_body(page, restored_png.value) == raw
                    expect(candidate_panel.get_by_text("当前候选版本 3 · 未审批")).to_be_visible()

                    # This browser keeps its unsaved draft while a separate client advances the head.
                    edit_title.fill("浏览器尚未保存的标题")
                    other = client.post(
                        candidate_url + "/commands",
                        json={
                            "command_id": "browser_other_client",
                            "expected_revision": 3,
                            "actor": "user",
                            "operations": [
                                {
                                    "op": "set_text",
                                    "node_id": title_node_id,
                                    "text": "另一个客户端标题",
                                }
                            ],
                        },
                    )
                    assert other.status_code == 200, other.text
                    save_edit = candidate_panel.get_by_role(
                        "button", name="保存为新版本", exact=True
                    )
                    with page.expect_response(candidate_url + "/commands") as stale:
                        save_edit.click()
                    assert stale.value.status == 409
                    # Do not read an error body through CDP. The UI alert below
                    # is specific to REVISION_CONFLICT; the HTTP suite verifies the code.
                    expect(candidate_panel.get_by_text("当前候选版本 4 · 未审批")).to_be_visible()
                    expect(candidate_panel.get_by_role("alert")).to_contain_text("标题草稿已保留")
                    expect(edit_title).to_have_value("浏览器尚未保存的标题")
                    assert client.get(candidate_url).json()["document"] == other.json()["document"]

                    refresh = candidate_panel.get_by_role("button", name="刷新候选", exact=True)
                    with page.expect_response(candidate_url + "/revisions/4/preview.png"):
                        refresh.click()
                    expect(edit_title).to_have_value("浏览器尚未保存的标题")
                    with page.expect_response(candidate_url + "/commands") as saved_draft:
                        save_edit.click()
                    assert saved_draft.value.status == 200, saved_draft.value.text()
                    request = saved_draft.value.request.post_data_json
                    assert request["expected_revision"] == 4
                    assert request["command_id"] != stale.value.request.post_data_json["command_id"]
                    assert request["operations"] == [
                        {"op": "set_text", "node_id": title_node_id, "text": "浏览器尚未保存的标题"}
                    ]
                    expect(candidate_panel.get_by_text("当前候选版本 5 · 未审批")).to_be_visible()
                    print("PASS: stale browser draft preserved and only reapplied on explicit save")

                    # Persist a command on the real backend, then drop its reply to this browser.
                    accepted_command = {}

                    def drop_saved_reply(route):
                        accepted_command.update(route.request.post_data_json)
                        assert accepted_command["expected_revision"] == 5
                        written = client.post(candidate_url + "/commands", json=accepted_command)
                        assert written.status_code == 200, written.text
                        assert written.json()["document"]["revision"] == 6
                        route.abort()

                    page.route(candidate_url + "/commands", drop_saved_reply, times=1)
                    edit_title.fill("回包丢失前保存的标题")
                    save_edit.click()
                    retry = candidate_panel.get_by_role("button", name="重试同一命令", exact=True)
                    expect(retry).to_be_enabled()
                    assert client.get(candidate_url).json()["document"]["revision"] == 6
                    newer = client.post(
                        candidate_url + "/commands",
                        json={
                            "command_id": "browser_other_after_drop",
                            "expected_revision": 6,
                            "actor": "user",
                            "operations": [
                                {
                                    "op": "set_text",
                                    "node_id": title_node_id,
                                    "text": "其他编辑者的新标题",
                                }
                            ],
                        },
                    )
                    assert newer.status_code == 200, newer.text
                    with page.expect_response(candidate_url + "/commands") as retried:
                        retry.click()
                    assert retried.value.status == 200
                    assert retried.value.request.post_data_json == accepted_command
                    expect(candidate_panel.get_by_text("当前候选版本 7 · 未审批")).to_be_visible()
                    expect(edit_title).to_have_value("其他编辑者的新标题")
                    expect(candidate_panel.get_by_role("alert")).to_contain_text(
                        "当前显示更新的版本"
                    )
                    assert client.get(candidate_url).json()["document"] == newer.json()["document"]
                    history = client.get(candidate_url + "/revisions").json()
                    assert [item["revision"] for item in history["revisions"]] == list(
                        range(7, 0, -1)
                    )
                    print("PASS: lost reply reuses command ID and shows the newer candidate head")
                    assert client.get("/api/designs/" + candidate_id).status_code == 404
                # A form change invalidates the old receipt and prevents saving it.
                title.fill("合成商品升级款")
                expect(save).to_have_count(0)
                expect(image).to_have_count(0)
                title.fill("合成商品新品")
            assert len(set(browser_saved.values())) == 6
            assert not errors, errors
            print("PASS: six explicit Canvas confirmations with exact persisted PNG bytes")
        finally:
            browser.close()
        assert client.get(doc_url).json() == before
        after_assets = asset_snapshot()
        assert all(after_assets.get(path) == digest for path, digest in before_assets.items())
        assert client.get("/api/design-brand-kits").json()["public_create_enabled"] is False

    # After the browser confirms candidates and the service releases its locks,
    # replay those exact requests through the trusted local Python seam and
    # verify persistence and subsequent command transactions.
    registry = load_brand_registry(Path(os.environ["POSTER_DESIGN_BRAND_REGISTRY_FILE"]))
    profile = configured_preview_font()
    assert profile is not None and profile.fingerprint == brand_catalog["font_fingerprint"]
    db = directory / "designs.sqlite3"
    manager = DesignManager(db, assets, brand_registry=registry)
    stored = []
    confirmed_pngs = {}
    histories = {}
    try:
        for index, (pin, payload, receipt, raw, edited_png, edited_receipt) in enumerate(accepted):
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
                        == 6
                    )
            candidate = manager.create_confirmed_template_candidate(**args)
            assert candidate.document_id == browser_saved[pin["template_id"]]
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
            current = manager.repository().get_versioned_revision(candidate.document_id)
            head_before = current.document.revision
            title_id = next(node.node_id for node in candidate.nodes if node.role == "title")
            command = CommandBatch(
                command_id="browser_title_edit",
                expected_revision=head_before,
                actor="user",
                operations=[SetText(node_id=title_id, text="合成商品升级款")],
            )
            result = manager.apply_versioned_commands(
                candidate.document_id, command, profile=profile
            )
            assert not result.replayed and result.revision.document.revision == head_before + 1
            assert result.revision.preview.png == edited_png
            assert result.revision.preview.receipt.preview_sha256 == edited_receipt
            assert manager.apply_versioned_commands(
                candidate.document_id, command, profile=profile
            ).replayed
            try:
                manager.apply_versioned_commands(
                    candidate.document_id,
                    command.model_copy(update={"command_id": "stale_browser"}),
                    profile=profile,
                )
            except RevisionConflictError:
                pass
            else:
                raise AssertionError("stale revision accepted")
            restored = manager.apply_versioned_commands(
                candidate.document_id,
                CommandBatch(
                    command_id="browser_restore",
                    expected_revision=head_before + 1,
                    actor="user",
                    operations=[RestoreRevision(revision=1)],
                ),
                profile=profile,
            ).revision
            assert restored.document == candidate.model_copy(update={"revision": head_before + 2})
            assert restored.preview == evidence and restored.restored_from == 1
            histories[candidate.document_id] = (result.revision, restored)
            stored.append(candidate)
        assert len({item.document_id for item in stored}) == 6
        with sqlite3.connect(db) as connection:
            assert (
                connection.execute(
                    "SELECT count(*) FROM design_versioned_candidate_previews"
                ).fetchone()[0]
                == 6
            )
        with sqlite3.connect(db) as connection:
            assert (
                connection.execute("SELECT count(*) FROM design_versioned_edits").fetchone()[0]
                == 18
            )
            assert (
                connection.execute("SELECT count(*) FROM design_versioned_edit_heads").fetchone()[0]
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
            edited, restored = histories[item.document_id]
            assert (
                repository.get_versioned_revision(item.document_id, edited.document.revision)
                == edited
            )
            assert repository.get_versioned_revision(item.document_id) == restored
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
        "PASS: six captured Chromium original/edited PNG previews → trusted V3 title edits, replay, restore, restart; legacy approval denied"
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="poster-brand-preview-") as workspace:
        run(Path(workspace))
