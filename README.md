# Poster Agent · 电商营销海报生成与验收

> **开源许可：** 本项目采用 [Apache License 2.0（Apache-2.0）](https://www.apache.org/licenses/LICENSE-2.0)，完整许可文本见根目录 [`LICENSE`](LICENSE)。正式发布前仍需核实代码、第三方依赖、字体、素材、示例数据及历史提交的权属和授权；Apache-2.0 不会自动授权你无权再许可的内容。详见 [发布准备清单](docs/open-source-release.md)、[贡献指南](CONTRIBUTING.md)、[行为准则](CODE_OF_CONDUCT.md)、[安全披露](SECURITY.md)。

本项目面向电商运营，将 **Brief → 人工确认 → 商品图海报生成 → 多版本修改 → OCR/规则验收 → 人工标注和可复现评测** 串成一个单机可运行的工作流。

> **适用范围：本地研究与产品 Demo。** 尚无登录、权限隔离、可靠任务队列、真实商品保真度验证和生产级事务；使用 `app.run_local` 启动，它会拒绝非回环绑定，应用层也会拒绝非 loopback 的直接请求、非本地 Host 和跨源请求（403）。这些是纵深防护，不是身份认证。不要直接公网部署，也不要用原始 Uvicorn 命令绕过启动检查。真实 Qwen 图片 API 可能产生费用，本地渐变背景不是 AI 生图。

## 快速启动

**Linux Docker Compose（单用户开发）**：在仓库根目录执行 `docker compose config --quiet`，然后 `docker compose up -d --build poster` 启动 CPU 工作台。`poster` 使用 host 网络，不发布 Docker 端口；镜像命令 `python -m app.run_local --port 8000` 只监听 `127.0.0.1:8000`（`docker compose ps` 的 PORTS 列为空）。`curl -fsS http://127.0.0.1:8000/health` 返回 `{"ok":true,"version":"0.3.2"}`；`/`、`/docs`、`/canvas` 返回 HTTP 200。停止并删除容器、保留命名卷：`docker compose down`（不要加 `-v` 或 `--volumes`）。可选 `generate` / `edit` / `vision` 模型 Profile，不开放公网。真实 GPU 验证待执行，图像编辑与 VLM 暂仅提供模型服务。详见 [Compose 部署手册](docs/compose-deployment.md)。

**目录技术评测：** 本地生成无需授权登记表或审核人。可用 `python -m scripts.technical_evaluation --images <图片目录> --price <测试价格> --output-dir <新输出目录> --apply` 自动建档并批量生成，授权与人工审核保留 `UNVERIFIED`；可选 `--cutout`、`--ocr` 执行已配置的本地模型。见 [图片目录技术评测](docs/technical-evaluation.md)。正式 M6 验收仍独立核验授权及人工审核。

要求 **Python 3.12**（由 uv 根据 `.python-version` 管理）与中文字体；Mac 使用 PingFang，Linux 使用 Noto Sans CJK。先安装 [uv 0.13.10](https://github.com/astral-sh/uv/releases/tag/0.13.10)（要求 `>=0.13.10,<0.14`，与 CI 对齐），不需要手动创建/激活 venv。

```bash
git clone https://github.com/avaargsh/poster-agent.git
cd poster-agent
uv python install 3.12
uv sync --locked
# 保留已有本地配置；仅在首次使用时复制模板
test -e .env || cp .env.example .env
uv run --locked python -m scripts.generate_demo
uv run --locked python -m app.run_local --port 8000
```

以上是 macOS/Linux 本地用户的最短启动路径；默认示例为本地程序渲染，不需要 API Key 或 OCR 模型。不要把本机服务映射到公网。开发者可另行执行 `uv run --locked python -m pytest -q` 与 `uv run --locked ruff check app scripts evals tests`，使用 `--reload` 进行本地开发。排查端口、字体和进程锁问题见 [本地启动与排障](docs/local-only-deployment.md)。

如需在画布中下载批准版 PNG，准备 Cairo、Fontconfig 和指定字体后，使用 `uv run --locked --extra mcp --extra raster python -m app.run_local --port 8000` 替代默认启动命令。默认 SVG 导出仍可用；完整步骤见 [画布审核与导出](docs/canvas-export.md)。

### 从哪里开始体验

先用上面的离线启动命令，不配置 API Key，也不启用模型 Profile。

1. **体验已保存设计的编辑与导出：** 打开 `/canvas`，用生成的示例商品图创建普通设计。修改标题或位置、保存、刷新验证版本，再按[画布审核与导出](docs/canvas-export.md)显式审核并导出。默认可用 SVG；PNG 需要本地栅格依赖。
2. **体验模板和品牌候选：** 在同一页展开“模板预览”。默认样式只生成临时 SVG；配置了[合成品牌注册和固定字体](docs/design-brand-kit-v1.md#本地-v3-确认编辑与历史工作台)后，才会出现可显式保存的品牌 PNG 候选。V3 候选支持受限标题编辑和历史恢复；显式启用已固定模型的本地 OCR 并配置具名审核凭据后，可检查当前版本标题、活动价、CTA 的候选区域文字。检查结果只显示匹配或需要人工复核，不写入旧审批/OCR 日志，不授予审批、导出或发布权限。它不是上一步的正式审批与导出产品路径。
3. **不要把演示当成发布验收：** 示例为合成素材，不证明真实 SKU 质量或 OCR 准确率；真实 OCR、外部模型和 M6 人工验收仍分开。

### 前提（Prerequisites）

在 Linux x86_64 上按上面的命令首次跑通时，实际使用的是：

- **uv 0.13.10**。执行 `curl -LsSf https://astral.sh/uv/0.13.10/install.sh | sh`，再按安装脚本的提示运行 `source "$HOME/.local/bin/env"`，把 `~/.local/bin` 放进 `PATH`。`uv --version` 输出 `uv 0.13.10 (x86_64-unknown-linux-gnu)`。
- **CPython 3.12.16**，是本次 Linux 实测的补丁版本（系统自带 `python3` 为 3.12.3）。`uv python install 3.12` 跟随可用补丁版本，并非固定 3.12.16。若需复现实测版本，先执行 `uv python install 3.12.16`，再对同步和运行命令显式传入 `--python 3.12.16`。
- **中文字体**。本机没有 `/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc`。`.env` 里 `POSTER_FONT_PATH` 留空时，示例渲染使用已安装的 `/usr/share/fonts/truetype/wqy/wqy-microhei.ttc`（文泉驿微米黑）。若本机缺少中文字体，先用系统包管理器安装 Noto Sans CJK 或文泉驿微米黑，再把实际字体文件路径写入 `POSTER_FONT_PATH`；Linux 可用 `fc-list :lang=zh file` 查找。
- `uv run --locked python -m scripts.generate_demo` 退出码为 0，并打印 `已生成 data/examples/sample_product.png, sample_logo.png, sample_preview.png`。

### 排障（Troubleshooting）

- 启动日志为 `Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)`。进程只监听 `127.0.0.1:8000`。
- `curl -fsS http://127.0.0.1:8000/health` 返回 `{"ok":true,"version":"0.3.2"}`。`/`、`/docs`、`/canvas` 以及这两个页面所引用的 `/static/...` 脚本均返回 HTTP 200。
- 在运行 `app.run_local` 的终端按 Ctrl+C（向该进程发送 SIGINT）后，日志依次出现 `Shutting down`、`Waiting for application shutdown.`、`Application shutdown complete.`、`Finished server process [...]`，之后 `127.0.0.1:8000` 不再接受连接。
- 停止后仍然留在磁盘上的有：`data/.posters.poster-agent-worker.lock`、`data/.executions.sqlite3.poster-agent-worker.lock`、`data/.checkpoints.sqlite3.poster-agent-worker.lock`、`data/executions.sqlite3`，以及示例 PNG、从模板复制的 `.env` 和 `uv sync` 创建的 `.venv/`。不要删除锁文件来解除占用。这些运行时文件已被 `.gitignore` 忽略，不要提交。

项目依赖以 `pyproject.toml` 为唯一声明、`uv.lock` 为可复现版本锁，开发依赖置于 `dev` 组。请用 `uv add` 更新依赖并同时提交锁文件；完整说明见 [uv 使用手册](docs/uv-workflow.md)。

打开 <http://127.0.0.1:8000>；API 文档在 <http://127.0.0.1:8000/docs>。首次示例会在 `data/examples/` 生成测试素材及预览图。若中文缺字，在 `.env` 中设置本机存在的 `POSTER_FONT_PATH`。示例生成命令在显式字体路径无效、或字体缺少示例中的字符（含价格数字与 ¥）时会报错，不会悄悄使用其他字体；留空则使用系统候选字体。

前端采用 **React 19 + TypeScript + Vite 7 + Tailwind CSS 4**，提供浅色侧栏工作台、独立滚动创作表单、预览缩放及手机布局。构建产物已随仓库保存，运行 Python 服务即可使用；开发与迁移边界见 [React 工作台说明](docs/react-workbench.md)。

**图层画布：** 从侧栏“图层画布”进入，或打开 <http://127.0.0.1:8000/canvas>。上传商品图后，可选择并拖动文字、商品和装饰图层，修改文案、价格、位置与外观，使用锁定、排序、撤销重做和刷新恢复。每次提交通过已有设计命令保存为新版本，属性草稿可在本页图层切换时保留。使用与验证见 [图层画布](docs/canvas-workspace.md)。

**实验性 VLM 质量评测：** 可离线读取当前设计库的 VLM 执行账本，与冻结的逐 SKU 人工类别标注 CSV 对照，计算 TP/FP/FN/TN、precision/recall/FPR 与未验证覆盖率；纯只读且无任何模型调用，不将 UNKNOWN 算作“没有缺陷”，不会放行发布。使用指南见 [VLM Shadow Calibration](docs/design-vlm-shadow-calibration.md)。

**实验性 Visual Critic 本地推理：** 在显式启用、配置本机 Ollama 模型和 named export reviewer 后，可对已批准的精确画布版本执行只读视觉诊断并持久化执行记录；默认禁用，失败保持 UNKNOWN，不自动修复或发布。配置与风险见 [本地 VLM Shadow 执行](docs/design-vlm-shadow-runs.md)。

**实验性修复闭环（API）：** 从已执行的 VLM 检查账本读取版本绑定的修复规划，显式创建修改提案，预览并人工确认后应用到新版本；重新审批、执行新的视觉检查，再比较两个历史检查的类别及严重度计数。仅对明确的标题/副标题可读性问题提供受限字号建议，不自动修改商品、价格或 CTA；趋势不是质量验收或发布授权。见 [Repair Planner 与复验](docs/design-repair-plan-preview.md)。

**MCP 修改建议：** 安装 `mcp` 可选依赖后，Codex、OpenCode 等宿主可分页查找已有设计、读取图层并提交结构化修改建议。画布侧栏提供持久设计库。用户在画布预览差异、显式应用后生成新版本，过期建议会被版本检查拒绝。配置与工具契约见 [MCP 修改建议](docs/mcp-edit-proposals.md)。

**画布审核与导出** 可在画布核对并确认精确版本，下载 SVG 或使用可选渲染器下载中文 PNG。支持版本冲突、响应丢失重试和审核凭据，配置见 [画布导出](docs/canvas-export.md)。

**历史版本** 支持分页回看与只读预览，将旧快照恢复为新版本，并沿用撤销、重做与原请求重试。使用说明见 [画布历史](docs/canvas-workspace.md#历史版本)。

**画布 AI 修改** 可使用本机 Codex 账号提交自然语言需求，查看后台任务、停止执行，并将结果送入建议预览与显式应用。默认关闭，启用与恢复说明见 [AI 修改任务](docs/canvas-agent-tasks.md)。

**Codex 账号实测** 已使用 ChatGPT 登录的 Codex CLI 完成真实读取、提案与状态查询，画布可预览实际模型生成的建议。可重复运行的验收脚本与证据范围见 [Codex 账号验收](docs/codex-account-acceptance.md)。

工作台按任务分为四个入口，单张创作与批量处理同级：

- **创作海报**：上传商品图后立即查看所选素材，填写文案并生成；右侧分别提供内容编辑、尺寸导出、检查与标注。自然语言需求为可选入口，历史版本可展开查看。
- **批量处理**：下载 CSV 表头模板，选择清单和图片，按「准备素材 → 检查清单 → 生成海报 → 审核与导出」推进。生成后可按商品编号查找、打开海报，或准备并下载离线审核包；右侧可恢复历史批次。
- **审核中心**：按原生版式查看待审海报；从当前批次进入时，仅筛选该批商品。离线表格进度作为可展开工具保留。
- **执行记录**：核对生成请求、恢复已保存海报，也可展开查看默认命令行批次记录。导航与海报操作标签支持方向键、Home 和 End。

切换入口不会自动生成海报、运行 OCR 或批准审核。只有点击生成后才开始处理；批次完成与质量验收通过是两种独立状态。

### 保存与恢复创作进度

创作页会在修改后自动保存文案、价格、需求描述和方形版式，也可点击「保存当前进度」。
刷新或重新打开页面后，点击「恢复上次草稿」继续填写；空白字段按原样恢复。
恢复会切换为手动填写并使用免费配色背景，仍需重新选择商品图和 Logo。
仅保存图片文件名，不保存图片内容、账号信息、审核批准状态或 AI 背景选项。

草稿保存在当前浏览器的本地存储中，使用不同浏览器、地址或端口无法共享；清理浏览器数据会删除它。
另一标签页修改草稿后，本页暂停自动保存并提示选择恢复或保存当前进度。
「删除已存草稿」只删除浏览器备份，保留当前表单；后续编辑会保存新的草稿。
浏览器禁止存储或容量不足时，页面会明确提示保存失败，并保留当前输入。
这些创作草稿用于继续填写，不作为人工审核或质量验收记录。

### 从本地工作台运行真实 M6 OCR（显式执行）

先在支持的平台中安装项目的 OCR 可选依赖与 PaddlePaddle 运行时（PaddleOCR 3.x），预先准备本地检测模型和识别模型。将以下变量写入**本机** `.env`（不要提交模型、客户素材或本机路径）：

```dotenv
POSTER_M6_OCR_DET_MODEL_DIR=/absolute/path/to/detection-model
POSTER_M6_OCR_REC_MODEL_DIR=/absolute/path/to/recognition-model
POSTER_M6_OCR_DEVICE=cpu
```

完成网页批次并点击「准备离线审核包」后，展开「OCR 证据与标注工具」，确认就绪，再显式点击「运行本机 PaddleOCR」。本入口复用 `scripts.capture_m6_paddle_ocr.capture`，一次只允许一个任务，不接收网页传入的路径或命令；后台仅对冻结审核包中的两种版式执行 OCR，成功时原子写入不可覆盖的证据 JSON。页面中的状态仅存于当前服务进程，**中途重启后要检查证据是否已发布**，而不能假定任务成功；重试前须确认原文件未存在。

若未安装官方版本或未配置两个本地模型目录，入口保持禁用。本功能没有对客户素材的授权判断，也不能将模型运行声明当作独立真实 OCR、人工审核或商品投放质量的证明。

**人工审核进度自动保存：** 方形海报与两种原生 4:5 审核支持未填完的草稿，停止输入后自动保存到本机，也可点击「保存进度」。再次打开同一图片版本、版式和审核员会恢复进度；多个页面同时修改时会保留当前输入并提示冲突。草稿不进入正式记录或评分，填写完成后需显式点击「提交审核」。详见 [审核进度保存](docs/review-progress.md)。

## 已实现能力（以当前 main 为准）

| 模块 | 当前能力 | 可信边界 |
| --- | --- | --- |
| M1 渲染与修订 | SKU/Logo 上传、1024×1024 预览、改价产生新版本、PNG 导出；本地背景或 Qwen-Image API | 10 MiB/1600 万像素限制、ICC→sRGB；原子文件替换与分阶段发布；仅本地 Demo |
| M2 Brief 与人工审核 | 规则/Qwen 结构化需求、LangGraph SQLite Checkpoint、规格人工确认 | 本地单进程工作流，没有登录和生产并发隔离 |
| M2/M7 执行可靠性 | AI 生图强制幂等键、执行历史、取消请求转 `UNKNOWN`、完整本地产物凭据核验与恢复、默认每小时 20 次和 1 路并发上限；启动时对执行库、Workflow 检查点库与海报目录取得独占锁 | macOS/Linux 本地文件系统；不能恢复缺失或损坏的产物；不保证跨系统 Exactly-Once |
| M3 Acceptance Gate | 文案/OCR、品牌词表、价格区域位置与冲突检查、报告 SHA-256、可视化诊断 PNG | OCR 缺失与不确定必须标 `UNVERIFIED`，不可冒充 PASS |
| M3 评测 | 合成 OCR 样本、20 张程序渲染 PNG、FP/FN/F1、逐版人工标注及 CSV | 合成数据不是真实业务精度；人工标签尚无独立审计 |
| M4a/M4b 多尺寸派生 | 三种安全缩放尺寸；4:5 原生提供经典分栏和商品主体优先两种版式 | 两种版式均有独立 OCR/规则报告；M5c 人工标注支持两种模板且按版式隔离，其他比例仍为安全缩放 |
| 真实 OCR 证据 | 独立 GitHub Linux CPU PaddleOCR 3.3.0 成功识别一张程序海报（7 行/7 坐标框）；本机 macOS arm64（PaddlePaddle 3.2.0 + PaddleOCR 3.3.0）已对 20 个 SKU 的 40 张导出图完成真实推理（293 行全部带检测框） | [Actions 证据](https://github.com/musuntana/poster-agent/actions/runs/39586650764)；本机记录为操作员侧证据，`model_runtime_attested=false`，识别准确率未经独立验证，人工评审与最终门禁未完成 |

**M4a 多尺寸安全派生已实现：** 从已保存的 1024×1024 PNG 离线导出 1080×1350（4:5）、1080×1920（9:16）、1200×675（16:9）。原海报整体等比例缩放、居中，空白部分模糊延展；不会重调 AI 或裁切中央内容。这**不是自适应重排**，新尺寸必须人工重新验收。详见 [M4a 说明](docs/m4a-channel-exports.md)。

**M4b 原生 4:5 布局：** 1080×1350，基于已保存的商品素材、Logo、背景和选定版本规格离线重排，不再次调用收费模型。现提供经典分栏（左侧促销文案、右侧商品）和商品主体优先（商品上方、促销下方）两种模板。M4c 已为两种模板提供独立 OCR/规则报告及各自的价格坐标区；M5c 已支持两种模板的独立人工标注与 CSV 导出，标签和报告均不得跨版式继承。旧三种比例安全缩放依然可选。详见 [M4b 开发说明](docs/m4b-native-feed.md)。

**M4c 独立 4:5 验收：** 经典分栏和商品主体优先版式均可对实际 1080×1350 PNG 执行规则检查或真实 PaddleOCR，使用不同价格坐标区域，并将报告绑定到当前 SKU、背景、Spec 和对应版式 PNG 的 SHA-256。默认不运行 OCR 时明确标记未验证，不继承方形版或另一版式的报告；人工标签同样按版式独立存储与导出。详见 [M4c 说明](docs/m4c-native-acceptance.md)。

**M5c 原生 4:5 人工质量标注：** 经典分栏和商品主体优先两种版式均可独立审核，在独立的 1080×1350 导出上审查商品完整度、可读性、构图及价格、标题、CTA。审核与原方图标签隔离，并绑定具体 PNG、源素材和规格 SHA-256；可导出专用 CSV，无法判断的标签不会被算作正确。两种版式的标签和 READY 状态均不得跨版式复用。详见 [M5c 说明](docs/m5c-native-human-review.md)。

**M5d 已新增 4:5 原生报告评测：** 对已有原生人工 CSV 与对应成功 PaddleOCR 报告做逐字段 TP/FP/FN/TN、弃判和覆盖率统计；活动价/原价必须同时核对文字及专属坐标，SKU 完整度、构图等仅做人工统计，不伪装为自动模型精度。没有真实报告则拒绝评分。参见 [M5d 评测说明](docs/m5d-native-evaluation.md)。

**M5h 本地验收队列：** 网页可选择经典分栏或商品主体优先两种 4:5 版式，分别查看最新版本的独立审核与 OCR 状态，并点击「打开审核」进入对应模板。M5d/M5e 可按指定版式独立评分，不能交叉复用人工标签和 OCR 结果；评测输出目录会绑定版式、审核员与 M5g 批次身份，阻止跨实验误覆盖旧证据。READY 不表示广告可投放。刷新不运行 OCR，也不自动放行。详见 [M5h 审核队列说明](docs/m5h-local-review-queue.md)。

**M14→M5g→M6 跨阶段证据链校验（M15）：** `scripts.verify_m14_lineage` 只读读取 M14 受控本地抠图账本、原始授权登记、M5g 实际海报批次、M6 方形/4:5 审核包。逐 SKU 重新核验两个阶段的 SHA-256（原图、透明候选、归一化原图）、M5g 创建凭据、冻结 v1 海报与 4:5 原生重新导出、M6 对照图和人工审查字段。阻断将另一批**各自有效但来源不同**的抠图与海报混用、图片被替换、缺失审核行、跨 SKU 错绑。正式验收默认至少 20 个独立 SKU；即使全量通过也固定 `model_runtime_attested=false`、`independent_review_attested=false` 和 `quality_accepted=false`，返回 `LINEAGE_VERIFIED_REVIEW_PENDING` 或操作员声明状态，保持真人评价/模型真实性的独立门禁。详细命令见 [M6 真实商品验收](docs/m6-real-sku-review-rubric.md)。

**真实本地 u2netp 批次运行（M14）：** 新增 `scripts.local_cutout_cohort`，在操作员本机用已有 M5g CSV 原图清单和 M6 授权 registry 进行真实抠图。先运行只读预检；只有明确加 `--apply` 才调用已安装的本地 rembg CLI。正式验收使用 `--purpose quality_acceptance`，要求至少 20 个不同 SKU，逐项核对 `AUTHORIZED`、授权引用、原图 SHA-256、SKU 唯一性、人工身份确认和 Logo 授权。提前核验预装 `u2netp.onnx` 的固定 SHA-256。每个成功 SKU 原子保存 `cutouts/<sku>.png`、原图副本与可复算的像素指标；失败时留下 INCOMPLETE 状态和失败代码，需要 `--retry-failed` 显式重试；已完成项不会再次推理，丢失或篡改结果会拒绝恢复。完成后生成 `manifest_with_cutouts.csv`，可直接交给原有 M5g `scripts.real_sku_batch`；`--verify` 为只读证据复核。机器环境、模型 SHA-256 和本地 CLI 执行结果仅是操作者侧的运行记录，`model_runtime_attested=false`，实际质量仍经过独立 M6 人工/真实 OCR 验收。操作说明见 [M6 样本验收协议](docs/m6-real-sku-review-rubric.md)。

**M6 抠图人工复核工作台（M16）：** M6 审核包生成后，批量页面的「逐 SKU 检查商品抠图」可直接显示原图与透明候选（棋盘背景），提示主体覆盖率/半透明区/机器风险，并记录每个 SKU 的主体、边缘、品牌保真与人工 PASS/FAIL。服务端只允许本机访问，读取前重新核对所有冻结图片、机器指标、批次凭据和 CSV SHA。保存使用最新审核 CSV SHA-256 的 Compare-and-Swap 防止跨标签页误覆盖，原 CSV 自动以哈希命名备份；仅更新人工评审和 UTC 时间，保留模型/图像证据。FAIL 必填原因，PASS 要求三项均为 PASS。保存后的 CSV 可通过 M6 ZIP 下载并由 `scripts.verify_m6_cutout_evidence` 独立复核；记录仍标记 `OPERATOR_ASSERTED_NOT_ATTESTED`，不启动 OCR、不自动放行。

**抠图质量离线审核证据（M13）：** 已完成的 M5g 批次通过现有「准备 M6 审核包」按钮或 `python -m scripts.prepare_m6_review --journal <batch>/batch_import_results.json --output-dir <new-folder> --apply` 生成 `m6_cutout_evidence.json`、`m6_cutout_reviews.csv`。对每个使用透明 PNG 的 SKU，生成左侧原图、右侧棋盘底透明图的 `images/<sku>-cutout-comparison.png`（1024×512），记录归一化 PNG SHA-256、主体覆盖率、柔化 alpha 比例、画布边缘接触、离散连通分量和主体内部 RGB 色差。所有机器风险仅用于排查优先级；人工检查主体完整性、边缘伪影、品牌标记，在 CSV 的三个 *_review 列分别填 PASS/FAIL；填入 reviewer_alias、UTC reviewed_at_utc，再据此填 human_accept。候选来源标记 `USER_SUPPLIED_OR_PREVIEW_NOT_ATTESTED`，**不会把保存的 PNG 或模拟模型测试当成真实 ONNX 运行证据**。无抠图的 SKU 以 NOT_APPLICABLE 独立保留一行。下载审核 ZIP 会先重新核对来源执行凭据、所有对照图像素及机器字段哈希，拒绝遗漏和篡改。审核表仍是待完成的操作员声明，现有 M6 的 OCR、授权与尺寸验收规则继续单独执行。

离线复核：`python -m scripts.verify_m6_cutout_evidence --package <m6-review-package-dir> --journal <batch>/batch_import_results.json`。正式验收要求至少 20 个不同 SKU；缺少人工标签时返回 HUMAN_REVIEW_REQUIRED；完整人工标签返回 OPERATOR_ASSERTED_NOT_ATTESTED 或 OPERATOR_REJECTED。报告保留 `model_runtime_attested=false`、`independent_human_review_attested=false`。不下载新模型、不发送数据、不更改海报或已保存审核表。

**显式本地商品抠图（M12）：** 单张海报选择商品图后，可点击「本地抠图预览」，调用操作员独立安装的开源 `rembg` CLI 与本地 `u2netp` ONNX 模型。页面并列展示原图/透明候选，人工确认后点击「使用抠图结果生成」；默认永远保留原图。生成时，`assets/product.png` 永久保留经过现有颜色规范化的原始图片，`assets/product_cutout.png` 是单独保存的候选，并将 `product_source_mode=cutout` 绑定到不可变海报规格、幂等凭据和批次账本。编辑海报时可按版本重新选择「原图/已保存抠图」，新版本及 4:5 原生导出与该版本绑定。实际预览仅生成临时图片，失败不会自动切换到云端或覆盖原图。抠图结果依然要求人工审核主体边缘、商品结构与 Logo；模型效果/商业许可需要独立验证。

本地 CPU 运行条件（**可选**，正常生成和 CI 均无需该依赖）：在兼容的 Python 3.12 环境中显式安装 `rembg[cpu,cli]`，预先将 `u2netp.onnx` 模型放入 `$POSTER_CUTOUT_REMBG_HOME/models/u2netp/u2netp.onnx`，设置 `POSTER_CUTOUT_REMBG_HOME` 为该目录的父级根目录，并通过 `shasum -a 256 .../u2netp.onnx` 校验模型、设置 `POSTER_CUTOUT_MODEL_SHA256` 为可信来源的固定 SHA-256，确保 `rembg` 可执行文件在 `PATH` 中。模型缺失、工具缺失、输出损坏、遮罩没有有效透明区或执行超时将返回 422/502/503。单次预览最长 60 秒；客户端须明确确认采用。此路径不安装依赖；模型哈希验证在 rembg 启动前完成，子进程禁用自动校验下载并封锁常见 HTTP 代理出口；请在无外网的受控运行环境验证。注意：`rembg` 对某些模型会使用首用下载机制，应先在受控的离线环境准备权重并验证其完整性。

批量 CSV 可选增加 `product_cutout_image` 列，指向上传的透明 PNG 文件名。预检逐 SKU 校验其与原图尺寸相同、存在有效商品主体和透明背景，将来源/抠图的哈希纳入当前请求指纹，再沿用现有幂等执行与恢复流程；批处理不会自动调用抠图模型。价格、商品规格与品牌素材由各 SKU 行独立控制。

**方形图层碰撞检测与安全偏移建议（M11）：** 创建和编辑表单的「高级：独立图层位置」新增「检测图层碰撞」及「应用安全偏移建议」。它使用与渲染器相同的字体度量计算标题组、价格信息、CTA 和可见 Logo 图层的像素边界；发现遮挡后由 /api/layout/inspect 返回具体图层与坐标，并寻找最小的合法标题/价格纵向位移。建议由操作员明确点击后写回表单，重新保存会生成不可变新版本。创建 API 会在付费背景模型调用前检查布局；修订和 CSV 批量预检同样执行几何检查，冲突的配置返回 422，原版本不被覆盖。网页版检测尚无上传图片背景内容感知，也不执行 OCR；最终创建会结合真实已上传 Logo 复核。该检查侧重前景文字/按钮/Logo 的边界交叠，照片与背景的主观视觉质量仍需人工评估。

**批量复用已保存的方形版式（M10）：** 在工作台中保存一张参考海报，然后切换到「批量」工作区，勾选「复用当前已保存海报的方形版式」，选择 v1/v2 等已发布历史版本并上传 CSV + 1–100 个 SKU 图片。点击「上传并预检」只复制参考版式的 `layout_id`、`product_align`、`product_scale` 和受限 `layer_layout` 到所有 SKU，**不复制商品图、品牌素材、背景、主标题、活动价、原价、CTA、审批或 OCR 结论**；随后由现有预检验证每行并冻结源文件 SHA、模板版本及最终 manifest SHA，用户仍需**另点生成**才能执行本地背景批次。恢复或续跑只读已经冻结的批次清单，源海报后续编辑不会影响该批次。命令行 CSV 也支持新增四个可选列，其中 `layer_layout` 是受限 JSON 对象文本。旧清单不需要修改。此能力仅涉及方形 1024×1024 海报，4:5 原生导出仍使用独立排版；生成成功不等于经过真实 OCR/人工审核。

**可编辑方形图层位置（M9）：** 方形 1024×1024 模板现在支持受控图层偏移。展开创建或编辑表单的「高级：独立图层位置」，可以单独调整标题组、价格组（含标签/原价）、CTA 按钮和品牌 Logo 的水平与垂直位置；默认偏移都是 0。配置使用 `layer_layout.schema_version=1` 与八个严格整数偏移，超界、不认识的字段、未来未支持的版本一律拒绝；没有该字段的历史海报仍能安全按默认构图打开。图层偏移保存到海报版本 JSON，并使用相同输入确定性生成方形 PNG。价格图层移动后，OCR 空间区域和诊断叠加图使用该版本的实际偏移坐标；旧 OCR/人工审核结果不跨版本继承。**不是任意拖拽图层、自由尺寸画布或生产审核能力**；批量应用图层模板和真实 SKU 视觉验收仍需进一步建设。

**方形海报可编辑版式（新增）：** 「创作海报」与「编辑当前版本」可以在经典左右分栏和商品主体优先两套 1024×1024 本地确定性版式中切换，并选择商品垂直位置（上/中/下）与大小（标准/紧凑）。本功能等比容纳原始商品图片，不对原图进行虚构抠图；文字、商品和 Logo 在固定安全区域内排版，超出长度限制时拒绝生成。每次调整通过已有 `expected_version` 乐观锁创建新的不可变 PNG/JSON 版本，不覆盖历史素材，不触发 Qwen 或 OCR；旧海报无需迁移，默认经典/居中/标准。真实 OCR 的活动价/原价空间判断和诊断叠加图按方形版式选择不同区域，原生 4:5 继续使用独立版式规则。**当前是离散的版式与位置控件，而非可任意拖拽图层或通用画布设计器；尚未证明商品保真、可读性、投放合规或真实客户图像质量。**

**活动预设（单图与批量清单）：** 「创作海报」可一键套用五组确定性本地文案配色预设，仅修改副标题、CTA 和风格（必须先退出已有 Brief 审核任务）；「批量处理」可上传现有 1–100 SKU CSV，选择相同预设后下载只补空白字段的新 CSV，再重新选择新清单和图片执行原有全批预检。模板绝不覆盖 SKU、图片引用、主标题、活动价、原价和已有文案。服务端拒绝不完整、重复、异常列和潜在电子表格公式内容，不保存源 CSV，不创建海报，不调用 Qwen 或 OCR。这是**可复用活动文案预设**，尚不是可编辑图层、响应式多布局模板或生产级模板库。

**M5g 本地商品批量导入（含历史批次浏览）：** CLI 与网页均支持 1–100 个 SKU 的全批预检、显式应用、逐 SKU 进度、幂等续跑与 `batch_import_results.json` 证据账本。网页通过本机 API 上传 CSV 与图片，强制本地免费背景；工作台也能只读查看默认 CLI 账本。该功能不执行 OCR，也不虚构真实商品评测成绩。参见 [M5g 本地批量导入](docs/m5g-local-batch-import.md)。

**M5f 已加固试验证据：** 原生 OCR 报告记录运行适配器、PaddleOCR/PaddlePaddle 包版本及架构（**仅诊断，不可当作真实模型执行证明**）；每次盘点或评分会把旧指标归档到 `history/`，通过 `latest_score_status` 避免旧 F1 被当成最新结果。参见 [M5f 试验防混淆说明](docs/m5f-evidence-run-safety.md)。

**M5e 已提供本地评测盘点：** 使用 `uv run --locked python -m scripts.native_trial --reviewer local-operator` 自动找出未审核、缺真实 OCR 或报告过期的原生 4:5 版本；显式加入 `--score` 才会复用 M5d 生成指标和完整 CSV 标签快照。会提示不同商品素材数量不足，避免多个改价版本被误当成独立商品。参见 [M5e 试验手册](docs/m5e-native-trial.md)。

**M5k 加固未完成批次检测：** M5g 导入账本写入预期 SKU 清单与最终完成状态，M5j 拒绝将中断后仅完成的部分 SKU 当作完整评测批次。旧 M5g 账本需幂等续跑补写完成状态，不增加 OCR/AI 调用。

**M5j 已支持按导入批次独立评分：** 使用 `uv run --locked python -m scripts.native_trial --reviewer local-operator --batch-journal data/eval_runs/m5g_import/batch_import_results.json` 仅盘点本批次最新 SKU 版本；全批 READY 后显式 `--score`，结果附带批次账本 SHA 和 SKU 清单。缺一个样本也不会自动缩小分母。详见 [M5j 批次独立评测](docs/m5j-batch-evaluation.md)。

**M6 逐 SKU OCR 与人工标签核对：** 已完成的网页批次在本地存在 OCR 采集证据后，可点击「查看逐 SKU OCR 核对」，选择 SKU，逐版式浏览经哈希校验的 OCR 文本、置信度、坐标及人工评审 CSV 的标题、售价和价格位置标签。只读取单个 SKU 的原图片验证 SHA-256，每版式最多展示 20 行、每行 160 字；无坐标明确标注未知。只读、不触发模型、不修改人工标签，也不自动计算质量 PASS。详见 [M6 评测协议](docs/m6-real-sku-review-rubric.md)。

**M6 OCR 标注预览网页闭环：** 已完成且准备好本地 M6 审核包的批次，网页新增「准备 OCR 标注预览」「下载 OCR 标注 ZIP」。仅当运营人员已通过 CLI 自行采集本地 OCR 证据时允许点击准备；下载时复核当前冻结 CSV、OCR 记录、来源图片和标注 ZIP 完整性。旧批次也可通过历史记录重新进入；按钮只生成预览，不执行 OCR、不自动评分。详见 [M6 操作协议](docs/m6-real-sku-review-rubric.md)。

**M6 OCR 人工复核标注包：** 保存真实 OCR 证据后，可运行 `uv run --locked python -m scripts.render_m6_ocr_overlays --package-dir /path/to/m6_review_package`。脚本复用冻结 CSV、OCR JSON 和图片 SHA-256 校验，生成**不覆盖原图**的 `m6_ocr_review_overlays.zip`（编号检测框 PNG + 来源清单），供人工查看文字位置；缺坐标保留未知，不自动评分或批准。详细见 [M6 评测协议](docs/m6-real-sku-review-rubric.md)。

**M6 OCR 空间证据：** PaddleOCR 采集现在连同置信度保存识别行对应的像素检测框（`bbox`），严格拒绝不合法及越界坐标；如果模型没有返回检测框，证据仍会将位置标为未知。最终报告统计已定位/未定位 OCR 行数，但不自动宣称价格位置或文案质量通过。详见 [M6 评测协议](docs/m6-real-sku-review-rubric.md)。

**M6 严格 OCR 采集一致性门禁：** `scripts.validate_m6_cohort` 新增可选 `--ocr-evidence <m6_paddle_ocr_evidence.json>` 和 `--require-ocr-evidence`。严格模式下，缺文件、过期/模拟的捕获结果、SKU×版式缺口、评审 CSV 哈希或图片身份失配都会 `BLOCKED`；通过也仅表示本地 JSON 与冻结评审记录一致（`MATCHED_DECLARED_REAL`），**不证明真实模型执行和识别准确率**。默认兼容原有元数据门禁，但明确标记 `ocr_capture_consistency=NOT_ASSESSED`。详见 [M6 评测协议](docs/m6-real-sku-review-rubric.md)。

**M6 真实 OCR 批次证据采集：** 新增 `scripts.capture_m6_paddle_ocr`，在本机对 M6 审核包的方形/4:5 PNG 用已安装的 PaddleOCR 3.x 和明确指定的检测、识别模型目录做真实识别；记录两种版式每张图的 SHA-256、OCR 文本/置信度、模型文件指纹和环境耗时。它拒绝不一致或篡改过的 CSV/图片，仅写入 `CAPTURED_REVIEW_REQUIRED` 的本地私有证据，**不会自动将任何结果判为 PASS、不会主动做模型下载，也不代替 20 个真实 SKU 的最终门禁**。详见 [M6 评测协议](docs/m6-real-sku-review-rubric.md)。

**M6 真实 SKU 评测准备：** 已提供 M5g 生成清单、授权治理表、人工审核工作表和本地证据门禁；`scripts.prepare_m6_review` 可在本地工作台运行期间直接复用导出逻辑，从完整 M5g 批次记录的精确海报版本离线生成方图及原生 4:5 图（即使之后编辑出了 v2，也不会悄悄改评 v2），不会再次启动 ASGI 服务，并生成全部为 `UNVERIFIED` 的本地审核草稿，`scripts.validate_m6_cohort` 则检查版本、创建凭据与本地图片/规格哈希以及 M5j 证据范围。两者都不运行真实 OCR、不调用收费模型、不替代人工验收。详见 [M6 评测协议](docs/m6-real-sku-review-rubric.md)。

**M6 审核包 ZIP 下载：** 已准备好的网页批次现在可以直接点击「下载审核包 ZIP」，包含官方 M6 CSV、准备摘要及与评审行匹配的方形 / 原生 4:5 PNG。服务器先在本机校验图片 SHA-256，限定文件清单和压缩包大小，拒绝符号链接和目录外文件；不会把同目录其他私有文件打包。下载是只读操作，不运行 OCR 或付费模型，不代表人工评测通过。详见 [M6 评测协议](docs/m6-real-sku-review-rubric.md)。

**M6 网页一键准备审核包：** 完成网页 M5g 批次后，可显式点击「准备 M6 离线审核包」，在该批次的 `POSTER_BATCH_DIR/<batch_id>/m6_review_package/` 生成不可覆盖的方形/4:5 图片与人工审核 CSV 草稿；复用现有本地离线导出器，严格保留原始凭据核验，仍不调用 OCR 或付费模型，不会自动验收。详见 [M6 评测协议](docs/m6-real-sku-review-rubric.md)。

**M6 网页进度预览：** 本地工作台支持选取人工填写的 M6 registry 与 output reviews 两份 CSV，实时统计各 SKU 的授权/独立性声明、方形与 4:5 审核进度及缺行、未验证的输出引用；服务仅在本机解析，不保存 CSV、不读取图片或调用模型。它不运行真实 OCR，不核实图片 SHA-256 与授权真实性，不能替代 `scripts.validate_m6_cohort` 最终证据门禁。详见 [M6 评测协议](docs/m6-real-sku-review-rubric.md)。

**公开目录 SKU Smoke Test（不是业务质量评测）：** 可从 Amazon Berkeley Objects（CC BY 4.0）数据集选取 20 张目录商品图，在本地跑通批量导入与原生 4:5 海报导出。价格为确定性合成值；该流程不抓取淘宝、拼多多或京东，不执行真实 OCR 或人工评分，也不能证明真实价格准确性。操作步骤与限制见 [公开 SKU Smoke Test](docs/public-abo-sku-smoke-test.md)。

**M5i 已支持按导入批次筛选审核队列：** 在现有 M5h 页面选择 M5g 的 `batch_import_results.json`，浏览器仅在内存中筛选对应 SKU，不上传该文件，也不改变全量 M5e 评分样本范围。详见 [M5i 本地批次筛选](docs/m5i-batch-review-scope.md)。

所有自动化质量检查仍需人工最终审核；尚未实现自主 VLM 修复、SKU 视觉保真验证或所有渠道原生响应式排版。

## 常用操作

各命令的参数、默认值和分组说明见 [命令行参考](docs/cli-reference.md)。

服务仅支持本机访问：`uv run --locked python -m app.run_local --port 8000`。开发时可加 `--reload`。不要用 `uvicorn app.main:app --host 0.0.0.0` 或反向代理/容器端口映射暴露服务；新增 Linux Compose 方式仅使用 host network 和原有回环启动器，不开放非回环访问；该启动保护不提供身份认证，原始 Uvicorn 命令也能绕过启动器。详见 [本地部署边界](docs/local-only-deployment.md)。

**无需云端 Key：** 网页选择本地背景，生成、修改并导出；`uv run --locked python -m scripts.generate_demo` 可检查本地字体与渲染。

**本地 API 生成第一张海报：** [API 快速开始](docs/api-quickstart.md) 给出在 `127.0.0.1:8000` 上用 curl 创建本地背景海报并下载 PNG 的命令。

**可选 Qwen 真实背景：** 在 `.env` 设置 `DASHSCOPE_API_KEY`、对应区域/Workspace 的 `QWEN_IMAGE_ENDPOINT`，以及 `QWEN_IMAGE_MODEL`。确保 Key、服务地域和模型互相匹配；勿将 `.env` 提交。详细变量模板见 [`.env.example`](.env.example)。Qwen 结构化 Brief 可按模板配置 `QWEN_CHAT_ENDPOINT`。

**M8 兼容图片响应：** Qwen 图片 API 在 `data[0]` 返回 HTTPS URL 或 `b64_json` 时均可解析 PNG/JPEG/WEBP；Base64 图片大小、像素、格式与 URL 下载接受相同的安全校验。仍不支持任意自定义 Provider、付费调用自动重试或生产多租户部署。适配来源、MIT 许可、离线测试和下一轮集成候选见 [上游模块集成记录](docs/upstream-integration.md) 与 [第三方源码声明](THIRD_PARTY_NOTICES.md)。

**OCR 环境诊断及真实单图推理（可选）：** 先按 [uv + OCR 安装说明](docs/uv-workflow.md#ocr-重依赖按需安装) 执行 `uv sync --locked --extra ocr`，再安装对应平台的 PaddlePaddle 推理引擎。

```bash
uv run --no-sync python -m scripts.ocr_probe
uv run --no-sync python -m scripts.generate_demo
uv run --no-sync python -m scripts.ocr_probe --infer --image data/examples/sample_preview.png
```

`--infer` 需额外安装真实 PaddlePaddle / PaddleOCR，使用 `uv run --no-sync` 保留平台专属推理包；安装见 [uv 工作流](docs/uv-workflow.md) 和 [本地 OCR 说明](docs/m3d-ocr-runtime.md)。Linux CI 的成功记录**不能当成 Mac 本机成功记录**。

**质量评测：** `uv run --locked python -m scripts.evaluate_acceptance` 重放合成文本测试；`uv run --locked python -m scripts.run_image_benchmark --ocr none` 生成 20 张 PNG 并标注 OCR 未运行；`--ocr paddle` 才调用真实本地 OCR。对实际海报请在网页中先人工审核并导出 CSV，再运行 `uv run --no-sync python -m scripts.evaluate_real_reports --annotations data/my-real-labels.csv --ocr-mode paddle`（要求已有与图片哈希一致的真实 OCR 报告）。

## GitHub Actions 额度策略

**不因每次 push 自动触发 CI。** Draft PR → Ready for review 时运行一次快速测试；修改后需要再次验证，则手动运行 CI quick 或给 PR 添加 `ci:run` 标签。完整离线评测选择手动 `full`；昂贵的 `Real PaddleOCR CPU` 仅手动执行。详细流程见 [docs/ci-budget.md](docs/ci-budget.md)。分支维护采用合并 PR 且 HEAD 精确匹配的保护策略，避免误删未完成工作。

## M7：当前安全与可靠性边界

- **已实现（本地单 Worker）**：非回环地址/请求保护、AI 强制幂等键、SQLite 付费并发与小时预算、超时或取消后的 `UNKNOWN` 处理、完整本地产物恢复。应用的 ASGI lifespan 会对 `POSTER_EXECUTION_DB`、`POSTER_CHECKPOINT_DB` 和 `POSTER_DATA_DIR` 申请独占 POSIX 文件锁，阻止其他进程在共享数据上同时启动或错误恢复未完成任务。
- **未实现（禁止公网或共享部署）**：用户认证、资源级权限、租户隔离、正式任务队列、分布式锁、每用户额度、经过真实计费/重启故障注入验证的生产恢复策略。
- **验证层级**：pytest/CI 仅证明模拟边界；真实 OCR 单图记录不能代表完整 M6。至少 20 个经授权 SKU 的真实 OCR、人工逐图复核和冻结证据仍未验收。

在 macOS/Linux 的本地文件系统运行 `uv run --locked python -m app.run_local --port 8000`。如果启动出现 `WorkerLockUnavailable`，先停止正在使用同一执行库、Checkpoint 库或海报目录的进程；不要删除磁盘上的锁文件。Windows 与网络文件系统不属于该锁的支持范围。见 [本地部署边界](docs/local-only-deployment.md) 与 [付费调用恢复手册](docs/paid-call-idempotency.md)。

## 代码入口与下一阶段

- `app/main.py` / `app/templates/index.html`：FastAPI 与前端；
- `app/compositor.py`、`app/storage.py`：确定性布局、版本素材；
- `app/review_service.py`、`app/workflows/review_graph.py`：规格确认与恢复；
- `app/execution_store.py`：执行账本与幂等；
- `app/acceptance.py`、`app/ocr_provider.py`、`app/ocr_price_layout.py`、`app/ocr_overlay.py`：质量检查、OCR、可视化；
- `app/human_annotations.py`、`evals/`：人工标签与评测。

**下一优先级：** 收集不少于 20 张真实商品海报、人工复核原生 4:5 与方形版本的文字/商品保真效果，并完成真实 OCR；随后再决定是否为 9:16 和 16:9 实现独立排版。VLM 自动修复、鉴权、多租户和异步队列仍属后续里程碑。

更多细节见 [当前文档索引](docs/README.md)，早期记录见 [历史归档](docs/archive/README.md)。


## License

The project license is Apache License 2.0 (`Apache-2.0`). See [`LICENSE`](LICENSE). Third-party dependencies, fonts, images, datasets, and other assets may have separate terms; review their provenance and permissions before redistribution.
