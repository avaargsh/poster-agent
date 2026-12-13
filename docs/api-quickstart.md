# 本地 HTTP API 快速开始

不打开浏览器，在本机用 curl 生成第一张海报并下载 PNG。背景使用程序渐变，不读取 `DASHSCOPE_API_KEY`，不调用 OCR。

本次命令在 Linux 上按仓库根目录实测。服务由 `uv run --locked python -m app.run_local --port 8000` 启动，日志为 `Uvicorn running on http://127.0.0.1:8000`。监听地址只有 `127.0.0.1:8000`。

本演练下载的文件是 PNG。画布 SVG 属于另一套设计接口，见文末边界。

## 前提

先完成 [README 快速启动](../README.md#快速启动)：安装 uv、`uv sync --locked`、准备 `.env`、安装可显示示例文案的中文字体，并执行：

```bash
uv run --locked python -m scripts.generate_demo
uv run --locked python -m app.run_local --port 8000
```

`generate_demo` 成功时打印 `已生成 data/examples/sample_product.png, sample_logo.png, sample_preview.png`。下面的商品图用 `data/examples/sample_product.png`（本次为 500×680 PNG）。`.env` 里的 `DASHSCOPE_API_KEY` 保持为空。

默认数据目录来自 [`.env.example`](../.env.example)：`POSTER_DATA_DIR=data/posters`。未设置时代码同样使用 `data/posters`。

## 调用顺序

在仓库根目录另开一个终端。四条命令按顺序执行。`poster_id` 每次新建都不同；下面用变量接住本次响应里的值。

### 1. 健康检查

```bash
curl -fsS http://127.0.0.1:8000/health
```

实测响应（去掉 `date` 与 `server`）：

```text
HTTP/1.1 200 OK
content-type: application/json

{"ok":true,"version":"0.3.2"}
```

### 2. 创建海报

本地背景不需要 `Idempotency-Key`。必填字段是商品图、`title`、`price`。这里显式写上 `background_mode=local`。未填写的副标题、风格和 CTA 由服务端填入默认值，见响应里的 `spec`。

```bash
curl -sS -D - -o /tmp/poster-create.json \
  -F "product=@data/examples/sample_product.png;type=image/png" \
  -F "title=电动牙刷" \
  -F "price=199" \
  -F "background_mode=local" \
  http://127.0.0.1:8000/api/posters
```

实测状态行：

```text
HTTP/1.1 201 Created
content-type: application/json
content-length: 631
```

实测响应体（按字段换行，内容与当次 JSON 一致）。`poster_id` 请以你自己的 `/tmp/poster-create.json` 为准：

```json
{
  "poster_id": "8b3d9708eb224b57af441173b88c0751",
  "version": 1,
  "spec": {
    "title": "电动牙刷",
    "subtitle": "品质生活 · 限时优惠",
    "price": "199",
    "original_price": null,
    "style": "蓝色科技风",
    "cta": "立即抢购",
    "background_mode": "local",
    "layout_id": "classic",
    "product_align": "center",
    "product_scale": "full",
    "product_source_mode": "original",
    "layer_layout": {
      "schema_version": 1,
      "title_dx": 0,
      "title_dy": 0,
      "price_dx": 0,
      "price_dy": 0,
      "cta_dx": 0,
      "cta_dy": 0,
      "logo_dx": 0,
      "logo_dy": 0
    }
  },
  "image_url": "/api/posters/8b3d9708eb224b57af441173b88c0751/versions/1/image",
  "versions": [1],
  "background_mode": "local",
  "product_cutout_available": false
}
```

不带 `Idempotency-Key` 时，每次 `POST /api/posters` 都新建一张海报。用同一张示例图和同样的文案再发一次，HTTP 仍是 201，`poster_id` 为 `07d4c97046254883836fefdbe19476ff`，与上一张不同。

### 3. 下载 PNG

`image_url` 是第 2 步响应里的路径。文件名可自定。

```bash
POSTER_ID=$(python3 -c 'import json; print(json.load(open("/tmp/poster-create.json"))["poster_id"])')
curl -fsS -o "poster-${POSTER_ID}-v1.png" \
  "http://127.0.0.1:8000/api/posters/${POSTER_ID}/versions/1/image"
```

实测下载（`poster_id` 为 `8b3d9708eb224b57af441173b88c0751`）：

```text
HTTP/1.1 200 OK
content-type: image/png
content-length: 56345
```

`file` 识别为 `PNG image data, 1024 x 1024, 8-bit/color RGB, non-interlaced`。这是固定 1024×1024 画布渲染出的海报，不是上传原图。字节数随商品图变化；56345 只对应当次示例图。

### 4. 再次读取元数据

服务重启后仍可用同一个 `poster_id` 取回第 2 步的 JSON，并再次下载 PNG。

```bash
curl -fsS "http://127.0.0.1:8000/api/posters/${POSTER_ID}"
```

实测 HTTP 200，`content-type: application/json`，`content-length: 631`。响应体与第 2 步创建结果相同。

## 文件落在哪里

HTTP 下载保存为当前目录的 `poster-<poster_id>-v1.png`。服务端同时把同一份字节写在数据目录：

```text
data/posters/8b3d9708eb224b57af441173b88c0751/versions/v1.png
```

当次该文件 56345 字节，与下载内容一致。同目录还有 `versions/v1.json`、`meta.json`，以及 `assets/product.png` 和 `assets/background.png`。打开 PNG 即可查看海报。`POSTER_DATA_DIR` 若改成其他目录，把 `data/posters` 换成那个目录。

## 常见错误

以下响应均在同一进程上用 curl 取得，已去掉 `date` 与 `server`。

**AI 背景缺少 Idempotency-Key。** M7 只在 `background_mode=ai` 时强制这个请求头。本地背景不需要。下面这条命令会在读取图片和调用模型之前被拒绝；本次未配置 DashScope，也没有发出付费请求。

```bash
curl -sS -D - -o /tmp/poster-ai-missing.json \
  -F "product=@data/examples/sample_product.png;type=image/png" \
  -F "title=电动牙刷" \
  -F "price=199" \
  -F "background_mode=ai" \
  http://127.0.0.1:8000/api/posters
```

```text
HTTP/1.1 428 Precondition Required
content-type: application/json

{"detail":"AI 生图可能产生费用，必须提供 Idempotency-Key。若上次请求结果未知，请先查询执行记录，不要直接发起新的付费请求。"}
```

查询单条执行记录的路径是 `/api/executions/{key}`。本文不调用它。带钥匙的重试、冲突和 `UNKNOWN` 见 [付费调用恢复手册](paid-call-idempotency.md)。

**Idempotency-Key 格式不对。** 本地背景可以带钥匙，但必须是 8–128 位字母、数字、下划线或短横线。`short` 被拒绝：

```bash
curl -sS -D - -o /tmp/poster-bad-key.json \
  -H "Idempotency-Key: short" \
  -F "product=@data/examples/sample_product.png;type=image/png" \
  -F "title=电动牙刷" \
  -F "price=199" \
  -F "background_mode=local" \
  http://127.0.0.1:8000/api/posters
```

```text
HTTP/1.1 422 Unprocessable Entity
content-type: application/json

{"detail":"Idempotency-Key 只能包含 8-128 位字母、数字、下划线和短横线"}
```

**Host 不是本机。** 即使 TCP 连的是 127.0.0.1，非回环 Host 也会被应用拒绝：

```bash
curl -sS -D - -o /tmp/poster-bad-host.json \
  -H "Host: example.com" \
  http://127.0.0.1:8000/health
```

```text
HTTP/1.1 403 Forbidden
content-type: application/json

{"detail":"Host 仅允许 localhost 或回环 IP；反向代理和 DNS 重绑定未受支持"}
```

文档中的启动命令只绑定回环地址。本次机器上另有地址 `172.30.0.2`，执行 `curl -m 3 http://172.30.0.2:8000/health` 时 curl 退出码为 7，stderr 为 `curl: (7) Failed to connect to 172.30.0.2 port 8000 after 0 ms: Couldn't connect to server`，没有 HTTP 响应体。

**跨源 Origin。** curl 默认不发送 `Origin`。若带上其他网站的 Origin，请求在进入创建逻辑前被拒绝：

```bash
curl -sS -D - -o /tmp/poster-bad-origin.json \
  -H "Origin: https://example.com" \
  -F "product=@data/examples/sample_product.png;type=image/png" \
  -F "title=电动牙刷" \
  -F "price=199" \
  -F "background_mode=local" \
  http://127.0.0.1:8000/api/posters
```

```text
HTTP/1.1 403 Forbidden
content-type: application/json

{"detail":"Origin 与本机页面不一致；已拒绝跨源请求"}
```

**商品图不是有效图片。** 把普通文本当成 PNG 上传：

```bash
printf 'not an image\n' > /tmp/not-an-image.png
curl -sS -D - -o /tmp/poster-bad-image.json \
  -F "product=@/tmp/not-an-image.png;type=image/png" \
  -F "title=电动牙刷" \
  -F "price=199" \
  -F "background_mode=local" \
  http://127.0.0.1:8000/api/posters
```

```text
HTTP/1.1 422 Unprocessable Entity
content-type: application/json

{"detail":"请上传有效的 PNG/JPG/WEBP 图片（尺寸至少 64×64）"}
```

**漏传商品图：**

```bash
curl -sS -D - -o /tmp/poster-missing-product.json \
  -F "title=电动牙刷" \
  -F "price=199" \
  -F "background_mode=local" \
  http://127.0.0.1:8000/api/posters
```

```text
HTTP/1.1 422 Unprocessable Entity
content-type: application/json

{"detail":[{"type":"missing","loc":["body","product"],"msg":"Field required","input":null}]}
```

## 清理

在运行 `app.run_local` 的终端按 Ctrl+C。本次发送 Ctrl+C 后，日志依次出现 `Shutting down`、`Waiting for application shutdown.`、`Application shutdown complete.`、`Finished server process [2575]`，随后连接 `127.0.0.1:8000` 被拒绝。

删除这次创建的海报目录。多次 `POST` 会得到多个 id，每个目录单独删除。下面用第 3 步留下的 `POSTER_ID`：

```bash
rm -rf "data/posters/${POSTER_ID}"
```

只删除你确认是这次演练生成的目录。不要删除锁文件，也不要靠删除锁文件来解除占用：

- `data/.posters.poster-agent-worker.lock`
- `data/.executions.sqlite3.poster-agent-worker.lock`
- `data/.checkpoints.sqlite3.poster-agent-worker.lock`

服务启动后会留下 `data/executions.sqlite3`。本文成功路径不发送 `Idempotency-Key`，不会为那次创建写入执行记录。`data/examples/` 里的示例图、`.env` 和 `.venv/` 可留在本机。这些运行时文件已由 `.gitignore` 忽略，不要提交。

## 本文不覆盖

- Qwen 真实背景。`background_mode=ai` 需要 `DASHSCOPE_API_KEY` 和匹配的 `QWEN_IMAGE_ENDPOINT`，并可能产生费用。上面只记录了缺少 `Idempotency-Key` 时的 HTTP 428。
- OCR、验收报告、人工审核和批量导入。
- 多用户、登录、权限、任务队列和生产部署。服务没有身份认证；不要绑定 `0.0.0.0`，不要把端口公布到公网。边界见 [本地部署边界](local-only-deployment.md)。
- 画布 SVG。预览路径是 `/api/designs/{document_id}/revisions/{revision}/preview.svg`。审批后的 PNG 还要可选栅格依赖，见 [画布导出](canvas-export.md)。
