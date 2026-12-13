"""Offline contract for docs/api-quickstart.md.

The documented curl sequence runs in-process through FastAPI's TestClient.
It does not open a socket, read a cloud API key, or run OCR.
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from app.main import app

ROOT = Path(__file__).resolve().parents[1]
DOC_PATH = ROOT / "docs" / "api-quickstart.md"
README_PATH = ROOT / "README.md"

AI_MISSING_KEY = (
    "AI 生图可能产生费用，必须提供 Idempotency-Key。若上次请求结果未知，"
    "请先查询执行记录，不要直接发起新的付费请求。"
)
BAD_KEY = "Idempotency-Key 只能包含 8-128 位字母、数字、下划线和短横线"
HOST_REJECTED = "Host 仅允许 localhost 或回环 IP；反向代理和 DNS 重绑定未受支持"
ORIGIN_REJECTED = "Origin 与本机页面不一致；已拒绝跨源请求"
BAD_IMAGE = "请上传有效的 PNG/JPG/WEBP 图片（尺寸至少 64×64）"
MISSING_PRODUCT = (
    '{"detail":[{"type":"missing","loc":["body","product"],"msg":"Field required","input":null}]}'
)

REQUIRED_CALLS = {
    ("GET", "/health"),
    ("POST", "/api/posters"),
    ("GET", "/api/posters/{poster_id}/versions/{version}/image"),
    ("GET", "/api/posters/{poster_id}"),
}


def _doc() -> str:
    return DOC_PATH.read_text(encoding="utf-8")


def _normalize_route(path: str) -> str:
    path = path.split("?", 1)[0]
    path = path.replace("${POSTER_ID}", "{poster_id}").replace("$POSTER_ID", "{poster_id}")
    path = re.sub(r"/[0-9a-f]{32}(?=/|$)", "/{poster_id}", path)
    path = re.sub(r"/versions/\d+(?=/|$)", "/versions/{version}", path)
    return path


def _documented_calls(text: str) -> list[tuple[str, str]]:
    logical = re.sub(r"\\\n", "", text)
    calls: list[tuple[str, str]] = []
    for command in re.findall(r"^curl\b.*$", logical, re.MULTILINE):
        match = re.search(r"http://127\.0\.0\.1:8000(/[^\s\"')]+)", command)
        assert match, command
        path = _normalize_route(match.group(1))
        explicit = re.search(r"(?:^|\s)-X\s+([A-Z]+)\b", command)
        if explicit:
            method = explicit.group(1)
        elif re.search(r"(?:^|\s)(?:-F|--form|-d|--data|--data-raw)\b", command):
            method = "POST"
        else:
            method = "GET"
        calls.append((method, path))
    return calls


def _route_mentions(text: str) -> set[str]:
    mentions = set()
    for raw in re.findall(r"`(/[^`\s]+)`", text):
        path = _normalize_route(raw)
        if path == "/health" or path.startswith("/api/"):
            mentions.add(path)
    return mentions


def _isolate_local_runtime(tmp_path: Path, monkeypatch) -> None:
    for key, name in (
        ("POSTER_DATA_DIR", "posters"),
        ("POSTER_EXECUTION_DB", "executions.sqlite3"),
        ("POSTER_CHECKPOINT_DB", "checkpoints.sqlite3"),
        ("POSTER_DESIGN_DB", "designs.sqlite3"),
        ("POSTER_DESIGN_ASSET_DIR", "design-assets"),
    ):
        monkeypatch.setenv(key, str(tmp_path / name))
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.delenv("QWEN_IMAGE_ENDPOINT", raising=False)

    async def unexpected_paid_call(style):
        raise AssertionError(f"quickstart must not call the image provider ({style})")

    monkeypatch.setattr("app.main.generate_ai_background", unexpected_paid_call)


def _client():
    return TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50031))


def test_quickstart_paths_exist_and_readme_links_the_doc():
    text = _doc()
    schema = app.openapi()["paths"]
    calls = _documented_calls(text)
    assert REQUIRED_CALLS <= set(calls)
    for method, path in calls:
        assert path in schema, path
        assert method.lower() in schema[path], (method, path)
    for path in _route_mentions(text):
        assert path in schema, path

    readme = README_PATH.read_text(encoding="utf-8")
    section = readme.split("## 常用操作", 1)[1].split("\n## ", 1)[0]
    assert "docs/api-quickstart.md" in section
    for marker in (
        "HTTP/1.1 200 OK",
        "HTTP/1.1 201 Created",
        "HTTP/1.1 403 Forbidden",
        "HTTP/1.1 422 Unprocessable Entity",
        "HTTP/1.1 428 Precondition Required",
        "1024×1024",
        "background_mode=local",
        "DASHSCOPE_API_KEY",
        "OCR",
        "多用户",
        AI_MISSING_KEY,
        BAD_KEY,
        HOST_REJECTED,
        ORIGIN_REJECTED,
        BAD_IMAGE,
        MISSING_PRODUCT,
        '{"ok":true,"version":"0.3.2"}',
    ):
        assert marker in text


def test_documented_local_sequence_writes_a_png(tmp_path, monkeypatch, product_bytes):
    text = _doc()
    _isolate_local_runtime(tmp_path, monkeypatch)
    poster_root = tmp_path / "posters"

    with _client() as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.text == '{"ok":true,"version":"0.3.2"}'

        created = client.post(
            "/api/posters",
            files={"product": ("sample_product.png", product_bytes, "image/png")},
            data={"title": "电动牙刷", "price": "199", "background_mode": "local"},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        poster_id = body["poster_id"]
        assert body["version"] == 1
        assert body["background_mode"] == "local"
        assert body["product_cutout_available"] is False
        assert body["versions"] == [1]
        assert body["image_url"] == f"/api/posters/{poster_id}/versions/1/image"
        spec = body["spec"]
        assert spec["title"] == "电动牙刷"
        assert spec["price"] == "199"
        assert spec["subtitle"] == "品质生活 · 限时优惠"
        assert spec["style"] == "蓝色科技风"
        assert spec["cta"] == "立即抢购"
        assert spec["background_mode"] == "local"
        assert spec["layout_id"] == "classic"
        assert spec["original_price"] is None
        assert spec["layer_layout"]["schema_version"] == 1

        image = client.get(body["image_url"])
        assert image.status_code == 200
        assert image.headers["content-type"] == "image/png"
        assert image.content.startswith(b"\x89PNG\r\n\x1a\n")
        assert image.content != product_bytes
        saved = poster_root / poster_id / "versions" / "v1.png"
        assert saved.is_file()
        assert saved.read_bytes() == image.content
        with Image.open(saved) as rendered:
            rendered.load()
            assert rendered.format == "PNG"
            assert rendered.size == (1024, 1024)
        assert "1024×1024" in text
        assert "versions/v1.png" in text

        again = client.get(f"/api/posters/{poster_id}")
        assert again.status_code == 200
        assert again.json()["poster_id"] == poster_id
        assert again.json()["image_url"] == body["image_url"]

        second = client.post(
            "/api/posters",
            files={"product": ("sample_product.png", product_bytes, "image/png")},
            data={"title": "电动牙刷", "price": "199", "background_mode": "local"},
        )
        assert second.status_code == 201, second.text
        assert second.json()["poster_id"] != poster_id


def test_documented_quickstart_errors(tmp_path, monkeypatch, product_bytes):
    _isolate_local_runtime(tmp_path, monkeypatch)
    form = {"title": "电动牙刷", "price": "199", "background_mode": "local"}
    product = {"product": ("sample_product.png", product_bytes, "image/png")}

    with _client() as client:
        missing_key = client.post(
            "/api/posters",
            files=product,
            data={**form, "background_mode": "ai"},
        )
        assert missing_key.status_code == 428
        assert missing_key.json()["detail"] == AI_MISSING_KEY

        bad_key = client.post(
            "/api/posters",
            headers={"Idempotency-Key": "short"},
            files=product,
            data=form,
        )
        assert bad_key.status_code == 422
        assert bad_key.json()["detail"] == BAD_KEY

        bad_host = client.get("/health", headers={"Host": "example.com"})
        assert bad_host.status_code == 403
        assert bad_host.json()["detail"] == HOST_REJECTED

        bad_origin = client.post(
            "/api/posters",
            headers={"Origin": "https://example.com"},
            files=product,
            data=form,
        )
        assert bad_origin.status_code == 403
        assert bad_origin.json()["detail"] == ORIGIN_REJECTED

        bad_image = client.post(
            "/api/posters",
            files={"product": ("not-an-image.png", b"not an image\n", "image/png")},
            data=form,
        )
        assert bad_image.status_code == 422
        assert bad_image.json()["detail"] == BAD_IMAGE

        missing_product = client.post("/api/posters", data=form)
        assert missing_product.status_code == 422
        assert missing_product.text == MISSING_PRODUCT

        assert list(tmp_path.glob("posters/*")) == []
