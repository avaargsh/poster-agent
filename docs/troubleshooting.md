# 本地安装与运行排障

本文按「现象 → 原因 → 处理」整理第一次在本机安装并运行 Poster Agent 时最常见的失败。反引号里的路径、环境变量、命令目标和报错原文都来自当前仓库。离线测试 `tests/test_troubleshooting_contract.py` 解析本文，核对这些引用是否真实存在。它不访问网络，不启动 Docker，不探测 GPU，也不绑定端口。

本文不证明 GPU 可用。uv、Docker、npm 和操作系统自己打印、且没有逐字写进仓库的句子，下面会直接说明，而不会编一句。

已有文档不要当成另一份完整排障手册：根 README 的「排障」是启动成功后的核对清单；端口、字体和进程锁的边界在 `docs/local-only-deployment.md`；锁依赖在 `docs/uv-workflow.md`；Linux Compose 在 `docs/compose-deployment.md`；curl 创建海报在 `docs/api-quickstart.md`。

## Python 或 uv 版本不被接受

**现象。** `uv sync --locked` 或 `uv run --locked` 在安装依赖之前就退出，或者当前解释器不是 3.12。

**原因。** `.python-version` 的内容是 `3.12`。`pyproject.toml` 写着 `requires-python = ">=3.12,<3.13"`，`[tool.uv]` 写着 `required-version = ">=0.13.10,<0.14"`。CI 使用的 uv 版本说明在 `docs/uv-workflow.md`。

**处理。** 在仓库根目录执行：

```bash
uv python install 3.12
uv sync --locked
```

先确认 `uv --version` 落在 `>=0.13.10,<0.14`。uv 在版本不符时打印的 stderr 没有收进本仓库，本文不引用它。

## `uv sync --locked` 不能完成

**现象。** 同步命令非零退出，后续 `uv run --locked` 也不能用仓库锁定的依赖。

**原因。** `uv sync --locked` 和 `uv run --locked` 要求已提交的 `uv.lock` 与 `pyproject.toml` 一致。`docs/uv-workflow.md` 说明锁文件落后时命令会报错，而不是悄悄改锁。不要手改 `uv.lock`。

**处理。** 在仓库根目录执行：

```bash
uv lock --check
uv sync --locked
```

默认安装不含 OCR 和 CairoSVG。只有文档要求时才执行 `uv sync --locked --extra ocr` 或 `uv sync --locked --extra raster`。日常本地渐变背景不需要这两项。锁不一致时 uv 的具体英文句子不在仓库里，以本机 `uv lock --check` 的输出为准。

## `.env` 缺少或变量不对

**现象。** 示例图字体报错，或者文件写到了意料之外的目录。

**原因。** 首次使用才复制模板。根 README 的命令是：

```bash
test -e .env || cp .env.example .env
```

`scripts/generate_demo.py` 调用 `load_dotenv(Path(".env"), override=False)`。已经存在的 shell 变量不会被 `.env` 盖掉。云端 Key 留空时，本地渐变背景仍可生成；这不是安装失败。

`.env.example` 里出现的变量名（含注释行里的可选 Compose 项）：

- `DASHSCOPE_API_KEY`
- `QWEN_IMAGE_ENDPOINT`
- `QWEN_IMAGE_MODEL`
- `POSTER_FONT_PATH`
- `POSTER_DATA_DIR`
- `POSTER_DESIGN_DB`
- `POSTER_DESIGN_ASSET_DIR`
- `QWEN_CHAT_ENDPOINT`
- `QWEN_CHAT_MODEL`
- `POSTER_CHECKPOINT_DB`
- `POSTER_EXECUTION_DB`
- `POSTER_BRAND_RULES_FILE`
- `POSTER_DESIGN_BRAND_REGISTRY_FILE`（可选品牌库；不配置时留空，见 [品牌套件](design-brand-kit-v1.md)）
- `POSTER_MAX_AI_GENERATIONS_PER_HOUR`
- `POSTER_MAX_CONCURRENT_AI_GENERATIONS`
- `POSTER_BUILD_TARGET`
- `POSTER_IMAGE_PROVIDER`
- `OMNI_IMAGE`
- `VLLM_IMAGE`
- `OMNI_GENERATION_MODEL`
- `OMNI_EDIT_MODEL`
- `VISION_MODEL`
- `GENERATION_GPU`
- `EDIT_GPU`
- `VISION_GPU`
- `HF_TOKEN`

本地首次运行实际要看的赋值是 `POSTER_FONT_PATH`（可空）、`POSTER_DATA_DIR=data/posters`、`POSTER_CHECKPOINT_DB`、`POSTER_EXECUTION_DB`，以及保持为空的 `DASHSCOPE_API_KEY`。`POSTER_BUILD_TARGET=default` 是轻量镜像。上面列表后半段在模板里是注释，不参与默认 CPU 启动。

**处理。** 没有 `.env` 就按上面的命令复制，不要覆盖已有文件，不要提交 `.env`。不要把 Key 写进仓库。

若 `POSTER_FONT_PATH` 指向的文件打不开，`scripts/generate_demo.py` 向 stderr 打印 `无法加载 POSTER_FONT_PATH 指定的字体；请检查路径或清空它以使用系统字体。`，并以 `SystemExit(2)` 结束。字体能打开但缺示例字符时，消息前缀是 `POSTER_FONT_PATH 指定的字体缺少示例字符：`，后半句是 `请使用支持这些字符的中文字体。`。把 `POSTER_FONT_PATH` 留空，或改成这台机器上真实存在的中文字体文件。

成功时 stdout 是 `已生成 data/examples/sample_product.png, sample_logo.png, sample_preview.png`。这三张 PNG 不在 Git 树里；`.gitignore` 忽略 `data/` 下的 PNG。目录 `data/examples` 在仓库中，其中有 `data/examples/brand_rules.sample.json`。

## 前端安装或构建失败

**现象。** 在前端目录执行 npm 失败。只想打开工作台的人不必安装 Node.js。

**原因。** 页面构建结果已经随仓库保存。`docs/react-workbench.md` 写明运行 Python 服务即可打开页面。`frontend/package.json` 的 engines 字段包含 `>=22.12.0`。同一文件里的脚本名包括 `dev`、`build` 和 `test:canvas`。npm 因 Node 版本过低而打印的原文没有收进本仓库。

**处理。** 只使用工作台时不要跑 npm：

```bash
uv run --locked python -m app.run_local --port 8000
```

要改前端时，按 `docs/react-workbench.md`，在 `frontend/package.json` 所在目录执行：

```bash
npm ci
npm run build
```

开发预览命令是 `npm run dev`，并且仍需要另一个终端里的 Python 服务听在端口 8000。前端测试脚本是 `npm run test:canvas`。锁定的依赖清单是 `frontend/package-lock.json`。

## `docker compose` 起不来

**现象。** `docker compose up -d --build poster` 之后，`curl -fsS http://127.0.0.1:8000/health` 没有返回 `{"ok":true,"version":"0.3.2"}`。

**原因。** `compose.yaml` 的服务 `poster` 使用 `network_mode: host`。`Dockerfile` 的启动行是 `CMD ["python", "-m", "app.run_local", "--port", "8000"]`，只绑定回环地址。该服务没有把容器端口发布到宿主机；`docs/compose-deployment.md` 写明 `PORTS 列为空` 是预期，不是端口没打开。

同一 `compose.yaml` 里还有服务 `image-generation`、`image-edit` 和 `vision`。`scripts/deployment_preflight.py` 里的 `PROFILE_SERVICES` 把它们对应到 profile `generate`、`edit` 和 `vision`。这些 profile 会声明 NVIDIA 设备。本文不证明 GPU 可用，也不把 `docker compose config --quiet` 成功当成模型已下载或已完成推理。

`scripts/posterctl.py` 与 `scripts/deployment_preflight.py` 在非 Linux 上抛出 `native Linux is required`。macOS 请用上一节的 uv 命令启动，不要改走 Compose。

**处理。** 在 Linux 的仓库根目录，使用根 README 和 `docs/compose-deployment.md` 已有的命令：

```bash
docker compose config --quiet
docker compose up -d --build poster
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

停止并保留命名卷：

```bash
docker compose down
```

不要加 `-v` 或 `--volumes`。不要为了 CPU 工作台追加 `--profile generate`、`--profile edit` 或 `--profile vision`。

可选预检会调用本机 Docker。离线测试不运行它们：

```bash
python3 -m scripts.deployment_preflight
python3 -m scripts.posterctl doctor
```

Docker 未安装、镜像拉取失败或构建失败时的英文句子来自 Docker，不在本仓库。`scripts/posterctl.py` 在子进程失败时向 stderr 打印 `BLOCKED:`，后接 `operator command failed; inspect local service status`。

只有明确要构建可选 OCR 镜像时，才使用 `docs/compose-deployment.md` 中的 `POSTER_BUILD_TARGET=ocr python3 -m scripts.posterctl install`。该命令会安装平台引擎。离线测试不执行它，也不证明 OCR 模型能加载。

## 端口被占用或绑定被拒绝

**现象。** 进程没有听在 8000 上，或者 curl 连不上 `127.0.0.1:8000`。

**原因。** `app/run_local.py` 的 `--port` 默认 8000。仓库源码里没有 address already in use 这一句；套接字绑定失败的原文来自运行时，本文不引用。端口解析失败时，源码中的句子是 `port must be an integer` 和 `port must be between 1 and 65535`。

主机不是数字形式的回环地址时，`validate_loopback_host` 的原文在 `app/run_local.py` 里分成相邻的两段字符串，运行时拼在一起。主机名走 `Only a numeric loopback IP (127.0.0.1 or ::1) is supported; ` 加 `network binding is disabled.`。非回环 IP 走 `Only a loopback IP (127.0.0.1 or ::1) is supported; ` 加 `binding to a network interface is disabled.`。`app/run_local.py` 把拼好的文本交给 `parser.error`。不要改用根 README 里写明不受支持的 `uvicorn app.main:app --host 0.0.0.0`。

若已有一个 Poster Agent 占用同一批数据文件，换端口不能绕过锁。`app/worker_lock.py` 的 `WorkerLockUnavailable` 在非 macOS/Linux 上使用 `Poster Agent's local single-worker lock requires macOS or Linux`。锁被占用时，源码是两段相邻字符串，运行时拼成一句：`A Poster Agent worker already owns the execution ledger, checkpoint DB, or ` 以及 `poster storage. Stop the other worker before restarting.`

**处理。** 先确认占用 8000 的是不是本项目。若是其他程序，按 `docs/local-only-deployment.md` 改端口：

```bash
uv run --locked python -m app.run_local --port 8001
```

然后打开该文档给出的 `http://127.0.0.1:8001`。若是另一个 Poster Agent，先停掉它，不要删除锁文件，再用原来的端口启动。锁文件名由 `POSTER_EXECUTION_DB`、`POSTER_CHECKPOINT_DB` 和 `POSTER_DATA_DIR` 推导，后缀写在 `app/worker_lock.py` 的 `poster-agent-worker.lock`。

## 模型或 OCR 固定配置缺失

**现象。** 本地渐变背景可以出图，但 OCR 入口不可用，或带固定 revision 的模型预检打印 `BLOCKED:`。

**原因。** 默认 `uv sync --locked` 不安装 ocr extra，仓库也不附带模型权重。`docs/design-ocr-offline-model-pins.md` 写明源码树不下载、不运送权重。

M6 网页采集在配置不齐时返回 HTTP 409，detail 为 `本机未配置 PaddleOCR 3.x/PaddlePaddle 与绝对路径的本地检测、识别模型目录`（`app/m6_ocr_capture_routes.py`）。它只读 `POSTER_M6_OCR_DET_MODEL_DIR`、`POSTER_M6_OCR_REC_MODEL_DIR` 和 `POSTER_M6_OCR_DEVICE`。这三个名字不在 `.env.example` 里。设备值不在允许集合中时，`scripts/capture_m6_paddle_ocr.py` 抛出 `设备仅允许 cpu/gpu/gpu:0`。证据文件已经存在时，detail 是 `OCR 证据已存在；禁止重复采集或覆盖`。

未安装 PaddleOCR 时，`app/ocr_provider.py` 抛出 `PaddleOCR 未安装或推理依赖不可用，参见 docs/uv-workflow.md`。包在但模型初始化失败时抛出 `PaddleOCR 模型无法初始化，请检查本机 CPU/模型依赖`。不加载模型的诊断命令是：

```bash
uv sync --locked --extra ocr
uv run --no-sync python -m scripts.ocr_probe
```

`scripts/ocr_probe.py` 在带有 `--infer` 却没有 `--image` 时调用 `parser.error`，原文是 `--infer requires --image`。诊断成功只表示环境检查跑完；`RESULT: diagnosis only; no OCR inference or accuracy measurement.` 是该脚本在不做推理时打印的句子。本文不把诊断输出当成真实 OCR。平台引擎的安装行在 `docs/uv-workflow.md`：`uv pip install --python .venv/bin/python paddlepaddle==3.2.0`。PaddlePaddle 不在 `uv.lock` 的默认环境中。

Design OCR 默认关闭。`compose.yaml` 将 `POSTER_DESIGN_OCR_RUNS_ENABLED` 默认设为 0。要走这条链路时才使用 `docs/design-ocr-offline-model-pins.md` 中的 `POSTER_DESIGN_OCR_RUNS_ENABLED=1`，并设置 `POSTER_DESIGN_OCR_MODEL_CONFIG_JSON`。该 JSON 变量出现在 `compose.yaml`，不在 `.env.example`。`app/designs/ocr_model_policy.py` 的失败原文包括：

- `local OCR model profile is required`
- `invalid local OCR model profile JSON`
- `unsupported local OCR model profile schema`
- `invalid model directories or SHA-256 pins`
- `model directory must be canonical and absolute`
- `model directory is not a real directory`
- `detection and recognition model directories must be separate`

HTTP 层对应 `app/designs/routes.py` 中的 `OCR_LOCAL_MODEL_PROFILE_UNAVAILABLE` 和 `pinned local OCR model profile unavailable`。

可选的 vision / generate / edit revision 不是本地 CPU 启动的前提。`scripts/pinned_omni.py` 在要求解析 pin 但没有 revision 时抛出 `explicit revision required`；只给了 manifest 时抛出 `manifest requires explicit revision`。`scripts/posterctl.py` 在选择了 vision、设置了 `POSTER_VISION_MANIFEST_SHA256`、却没有 `POSTER_VISION_REVISION` 时抛出 `manifest verification requires an explicit vision revision`。`scripts/model_snapshot.py` 抛出 `revision must be a full lowercase commit SHA` 和 `missing or invalid snapshot directory`。摘要格式不对时，`scripts/pinned_vision.py` 抛出 `manifest SHA must be a full lowercase SHA256 digest`。这些检查依赖本机模型缓存，posterctl 路径还会调用 Docker。离线测试不运行它们，也不证明 GPU 可用。

相关名字还有 `POSTER_GENERATE_REVISION` 和 `POSTER_EDIT_REVISION`。`docs/pinned-vision-serving.md` 写明：`A pin in a .env file alone does not opt in: export it in the shell.`

## 数据目录不能写

**现象。** `uv run --locked python -m scripts.generate_demo` 以退出码 2 结束，stderr 含有 `无法写入示例图片：` 和 `请检查 data/examples 下的路径和写入权限。`

**原因。** `scripts/generate_demo.py` 要在 `data/examples` 下写出示例 PNG。目录当前用户不可写，或目标不是可替换的普通文件时，会走到这个分支。不是普通文件时的源码片段是 `不是可替换的普通文件`。

海报正文目录来自 `POSTER_DATA_DIR`。`.env.example` 与 `app/storage.py` 的默认赋值都是 `POSTER_DATA_DIR=data/posters`。`app/storage.py` 和 `app/worker_lock.py` 都会创建目录。仓库里没有单独的 Permission denied 句子；操作系统的权限英文不在源码中。`.gitignore` 含有忽略规则 data/posters/，所以全新检出通常还没有该目录，第一次成功写入才会创建。离线测试不修改目录权限，也不能证明这台机器上的目录可写。

**处理。** 让当前用户可以在 `data/examples` 创建文件，并可以创建 `POSTER_DATA_DIR` 指向的目录。不要把该变量指到当前用户不可写的路径。不要靠删除锁文件来处理权限或占用。

## API 快速开始返回错误

**现象。** 健康检查已经返回 `{"ok":true,"version":"0.3.2"}`，但 `docs/api-quickstart.md` 里创建海报的请求返回 4xx。

**原因。** 服务需要先用 `uv run --locked python -m app.run_local --port 8000` 听在 `127.0.0.1:8000`。本地背景不要改成收费模式。下列 detail 均能在当前源码或该快速开始文档的记录里找到。本文不重新发起 HTTP 请求。

**处理。**

- 请求使用了 `background_mode=ai` 且没有 Idempotency-Key。`app/main.py` 的两段字面量是 `AI 生图可能产生费用，必须提供 Idempotency-Key。若上次请求结果未知，` 和 `请先查询执行记录，不要直接发起新的付费请求。`，运行时拼成 HTTP 428 的 detail。本地演练保持 `background_mode=local`，并让 `DASHSCOPE_API_KEY` 保持为空。带钥匙的重试见 `docs/paid-call-idempotency.md`。
- 钥匙格式不对。`app/execution_store.py` 的原文是 `Idempotency-Key 只能包含 8-128 位字母、数字、下划线和短横线`。
- Host 不是本机。`app/main.py` 的原文是 `Host 仅允许 localhost 或回环 IP；反向代理和 DNS 重绑定未受支持`。
- 带了其他网站的 Origin。`app/main.py` 的原文是 `Origin 与本机页面不一致；已拒绝跨源请求`。
- 商品图不是有效图片。`app/main.py` 的原文是 `请上传有效的 PNG/JPG/WEBP 图片（尺寸至少 64×64）`。
- 漏传商品图。响应体 `{"detail":[{"type":"missing","loc":["body","product"],"msg":"Field required","input":null}]}` 记录在 `docs/api-quickstart.md` 和 `tests/test_api_quickstart_contract.py`。这是框架对缺失字段 `product` 的校验结果，不是 `app/` 里手写的整段 JSON。

创建请求需要的示例图由 `uv run --locked python -m scripts.generate_demo` 写到 `data/examples`。调用顺序、字段和清理方式以 `docs/api-quickstart.md` 为准。

## 离线测试没有核实的事

`tests/test_troubleshooting_contract.py` 只读取本文和仓库文件。它核对反引号中的路径是否存在，环境变量名是否出现在本文以外的仓库文件里，以及 `python -m`、`python3 -m`、`npm run`、`uv` 和 `docker compose` 的目标是否在仓库中有对应模块、脚本、服务或 profile。它不访问网络，不启动 Docker，不探测 GPU，不绑定端口，也不修改数据目录权限。

因此下面这些只能在你自己的机器上看到，本文不编造原文：

- uv 在版本或锁文件不符时的 stderr
- Docker Engine 缺失、镜像拉取或镜像构建失败时的原文
- 端口已被占用时，由运行时打印的绑定失败原文
- 操作系统的 Permission denied 原文
- GPU、NVIDIA Container Toolkit、模型权重下载或真实 OCR 推理是否成功

本文不证明 GPU 可用。
