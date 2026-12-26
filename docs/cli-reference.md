# 命令行参考

本页列出 `scripts/` 中带命令行界面的模块，以及 `app.run_local`。一句话用途来自模块说明、README 和现有手册。选项、默认值和可选值来自实际解析器，不另补没有出现的开关。

使用 argparse 的命令都接受 `-h` / `--help`。下面的表省略这两项。`--help` 没有写帮助文字时，说明列记为「--help 未提供说明」。开关未传入时默认是 `false`。

在仓库根目录用锁定环境调用：`uv run --locked python -m <模块>`。OCR extra、独立的模型下载环境，或 Linux 主机上的 `python3 -m`，只在该命令下已有手册写明时另外注明。

本页只列命令行。本机 HTTP API 的请求顺序不在这里。

`scripts/gpu_capacity.py` 和 `scripts/verify_m6_ocr_capture.py` 只被其他模块导入，没有命令行入口。

标成「内部/证据工具」的命令用来核对证据、观察环境或做迁移门禁，不是日常生图入口。

## 启动与演示

### `app.run_local`

在回环地址启动未鉴权的本地演示服务。

资源：只接受数字回环 IP。这个启动器本身不加载 OCR，也不调用付费生图。

```bash
uv run --locked python -m app.run_local --help
```

详细说明：[本地部署边界](local-only-deployment.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--host` | `127.0.0.1` | 只能填写数字回环 IP（帮助文本写明 default: 127.0.0.1）。 |
| `--port` | `8000` | （--help 未提供说明）。 |
| `--reload` | `false` | 开启本地开发自动重载。 |

### `scripts.generate_demo`

生成无版权外部依赖的教学示例商品与 Logo，并输出示范海报。

资源：本地 Pillow 渲染，不读取云端 Key。字体可以用环境变量 POSTER_FONT_PATH 指定，这不是命令行参数。

```bash
uv run --locked python -m scripts.generate_demo
```

模块正文在导入时执行，不解析参数。多写的参数会被忽略，命令仍会写示例图。

详细说明：[uv 工作流](uv-workflow.md)、[本地部署边界](local-only-deployment.md)。

没有命令行参数。

### `scripts.design_demo`

把离线设计文档、SVG 和 manifest 写到一个新目录。不调用模型，不访问网络。

```bash
uv run --locked python -m scripts.design_demo --help
```

详细说明：[画布基础](ai-canvas-foundation.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--output-dir` | 必填 | 要新建的目录。已存在的目录不会被覆盖。 |

### `scripts.posterctl`

本机 Linux 上的运维命令。不删除数据卷。

资源：Compose 部署手册要求原生 Linux。`--infer` 会传给非备份子命令；是否真的推理，以该手册里的 smoke 说明为准。

```bash
uv run --locked python -m scripts.posterctl --help
```

部署手册在 Linux 主机上写的是 `python3 -m scripts.posterctl`。下面是同一模块的锁定环境调用。

详细说明：[Compose 部署手册](compose-deployment.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `command` | 必填 | （--help 未提供说明）。可选值：plan、doctor、install、start、stop、status、smoke、backup、restore。 |
| `operands` | `[]` | （--help 未提供说明）。零个或多个。 |
| `--stopped` | `false` | （--help 未提供说明）。 |
| `--sha256` | 无 | （--help 未提供说明）。 |
| `--profile` | `[]` | （--help 未提供说明）。可选值：generate、edit、vision。可重复传入。 |
| `--wait-timeout` | `1800` | （--help 未提供说明）。 |
| `--infer` | `false` | （--help 未提供说明）。 |

## 评测

### `scripts.evaluate_acceptance`

用手工编写的合成 OCR 文本回放字段检查。脚本会注明这不是真实 PaddleOCR 准确率。

```bash
uv run --locked python -m scripts.evaluate_acceptance --help
```

归档文档不是当前行为的唯一说明。选项以本节的表和 `--help` 为准。

详细说明：[早期 M3b 记录](archive/m3b-evaluation.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--dataset` | `evals/datasets/m3b_synthetic_ocr_v1.json` | （--help 未提供说明）。 |
| `--output-dir` | `data/eval_runs/m3b` | （--help 未提供说明）。 |

### `scripts.run_image_benchmark`

渲染 20 张程序生成的 PNG，并按 `--ocr` 决定是否运行真实 PaddleOCR。

资源：`--ocr paddle` 才调用本地 PaddleOCR。默认 `none` 不会测量 OCR 准确率。

```bash
uv run --locked python -m scripts.run_image_benchmark --help
```

真实 OCR 按 uv 工作流安装 extra 和平台推理包后，用 `uv run --no-sync` 运行。

详细说明：[本地 OCR 说明](m3d-ocr-runtime.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--output-dir` | 无；省略时 `--ocr none` 为 `data/eval_runs/m3b_images`，`--ocr paddle` 为 `data/eval_runs/m3b_images_paddle` | 不传时，真实 OCR 与离线模式使用不同的默认目录。 |
| `--ocr` | `none` | （--help 未提供说明）。可选值：none、paddle。 |

### `scripts.evaluate_real_reports`

用人工 CSV 对照已经保存的验收报告。标签由标注者提供，指标不是独立审计结论。

资源：`--ocr-mode` 选择要读取的 `acceptance.<mode>.json`。本命令不重新跑 OCR。

```bash
uv run --locked python -m scripts.evaluate_real_reports --help
```

详细说明：[人工标注](m3c-human-review.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--annotations` | 必填 | （--help 未提供说明）。 |
| `--output-dir` | `data/eval_runs/m3b_real` | （--help 未提供说明）。 |
| `--ocr-mode` | `paddle` | （--help 未提供说明）。可选值：none、paddle。 |

### `scripts.evaluate_native_real_reports`

用操作员 CSV 给已经保存的原生 4:5 OCR 结果打分。

资源：模块说明写明：不生成图片、不跑 OCR 推理、不调用外部模型。缺少真实原生 PaddleOCR 报告会直接失败。

```bash
uv run --locked python -m scripts.evaluate_native_real_reports --help
```

详细说明：[4:5 原生 OCR × 人工评测](m5d-native-evaluation.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--annotations` | 必填 | 从 /api/annotations/native-4x5/export.csv 导出的 CSV。 |
| `--output-dir` | `data/eval_runs/m5d_native_real` | （--help 未提供说明）。 |

### `scripts.native_trial`

盘点原生 4:5 海报缺了哪些人工审核或 OCR 证据；只有显式 `--score` 才评分。

资源：默认不调用 PaddleOCR 或生图模型。命令结束时会打印「此命令未执行 OCR 推理」。

```bash
uv run --locked python -m scripts.native_trial --help
```

详细说明：[M5e 试验手册](m5e-native-trial.md)、[M5j 批次独立评测](m5j-batch-evaluation.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--reviewer` | 必填 | M5c 审核人别名，例如 local-operator。 |
| `--output-dir` | `data/eval_runs/m5e_native_trial` | （--help 未提供说明）。 |
| `--variant` | `feed_4x5_native` | 要盘点或评分的独立原生 4:5 模板（帮助文本写 default classic）。可选值：feed_4x5_native、feed_4x5_native_product_focus。 |
| `--score` | `false` | 用已有的 M5d 评测器打分（需要完整且有效的报告）。 |
| `--batch-journal` | 无 | 可选的 M5g batch_import_results.json；只给每个 SKU 的最新版本打分。 |

### `scripts.technical_evaluation`

从图片目录做本地技术检查。不要求授权登记表，也不代替正式 M6 人工验收。

资源：`--cutout` 运行已配置的本地 u2netp。`--ocr` 对两种版式运行本地 PaddleOCR。不加这两个开关时不跑对应模型。

```bash
uv run --locked python -m scripts.technical_evaluation --help
```

手册里的真实 OCR 路径使用 `uv run --no-sync`。

详细说明：[图片目录技术评测](technical-evaluation.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--images` | 必填 | （--help 未提供说明）。 |
| `--output-dir` | 必填 | （--help 未提供说明）。 |
| `--price` | 必填 | 显式测试价格，不是推断出来的商品价格。 |
| `--apply` | `false` | （--help 未提供说明）。 |
| `--cutout` | `false` | 运行已配置的本地 u2netp 模型。 |
| `--ocr` | `false` | 对两种输出版式运行本地 PaddleOCR。 |
| `--det-model-dir` | 无 | （--help 未提供说明）。 |
| `--rec-model-dir` | 无 | （--help 未提供说明）。 |

### `scripts.real_sku_batch`

离线预检真实商品 CSV。只有 `--apply` 才写入本地背景海报。

资源：`--apply` 的帮助文本写明不调用 AI。

```bash
uv run --locked python -m scripts.real_sku_batch --help
```

详细说明：[真实商品 CSV 安全导入](m5g-local-batch-import.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--manifest` | 必填 | （--help 未提供说明）。 |
| `--output-dir` | `data/eval_runs/m5g_import` | （--help 未提供说明）。 |
| `--apply` | `false` | 真正创建本地背景海报（不调用 AI）。 |
| `--m6-registry` | 无 | 冻结 M6 登记表，与预检报告同时提供。 |
| `--m6-preflight-report` | 无 | 冻结 READY_FOR_LOCAL_BATCH 报告。 |

### `scripts.import_abo_sample`

下载一小份 CC BY 4.0 的 Amazon Berkeley Objects 样本，可选再在本地生图。

资源：新样本从代码里的固定 S3 源下载，需要网络。`--apply` 才经 M5g 生成本地海报。价格是合成值，不是业务评测。

```bash
uv run --locked python -m scripts.import_abo_sample --help
```

详细说明：[公开 SKU Smoke Test](public-abo-sku-smoke-test.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--limit` | 无 | SKU 数量（帮助文本：新下载默认 20；复用已有样本时省略，则用记录中的行数）。 |
| `--output-dir` | `data/real_trial/abo_public_sample` | （--help 未提供说明）。 |
| `--apply` | `false` | 经 M5g 生成本地海报，并盘点 M5j 是否就绪。 |

### `scripts.prepare_m6_review`

从已完成的 M5g 批次准备本地 M6 审核包。

资源：命令说明写明不调用模型或 OCR。

```bash
uv run --locked python -m scripts.prepare_m6_review --help
```

详细说明：[M6 评测协议](m6-real-sku-review-rubric.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--journal` | 必填 | （--help 未提供说明）。 |
| `--output-dir` | `data/eval_runs/m6_review_package_001` | （--help 未提供说明）。 |
| `--apply` | `false` | （--help 未提供说明）。 |
| `--review-latest` | `false` | 单独冻结每个 SKU 最新发布版本的未审核快照。 |

### `scripts.local_cutout_cohort`

操作员发起的本地 u2netp 技术或质量试验，可中断后续跑。

资源：模块说明写明默认只读、只在本机运行。`--apply` 才对未完成的 SKU 调用已固定的 rembg。这不是自动的人工或模型认证。

```bash
uv run --locked python -m scripts.local_cutout_cohort --help
```

详细说明：[M6 评测协议](m6-real-sku-review-rubric.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--manifest` | 必填 | （--help 未提供说明）。 |
| `--registry` | 无 | （--help 未提供说明）。 |
| `--purpose` | `technical_evaluation` | （--help 未提供说明）。可选值：technical_evaluation、quality_acceptance。 |
| `--output-dir` | 必填 | （--help 未提供说明）。 |
| `--apply` | `false` | （--help 未提供说明）。 |
| `--retry-failed` | `false` | （--help 未提供说明）。 |
| `--verify` | `false` | （--help 未提供说明）。 |

### `scripts.evaluate_design_vlm_shadow`

把已经记在本地账本里的 Visual Critic 结果，对照一份冻结的人工 CSV。

资源：这是只读对照，不在本命令里发起 VLM 推理。费率参数只用于墙钟时间估算。

```bash
uv run --locked python -m scripts.evaluate_design_vlm_shadow --help
```

详细说明：[VLM 质量标注对照](design-vlm-shadow-calibration.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--db` | 必填 | 已有的本地 designs.sqlite3。 |
| `--labels` | 必填 | 人工分类复核 CSV。 |
| `--resource-hourly-rate-usd` | 无 | 可选。操作员提供的本地资源每小时费率，只用于墙钟时间估算。 |

### `scripts.validate_m6_cohort`

校验本地 M6 真实 SKU 证据包。

定位：内部/证据工具。

资源：命令说明写明不调用 OCR 或模型。

```bash
uv run --locked python -m scripts.validate_m6_cohort --help
```

详细说明：[M6 评测协议](m6-real-sku-review-rubric.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--manifest` | 必填 | 已冻结的 M5g CSV。 |
| `--registry` | 必填 | 本地 M6 cohort 登记 CSV。 |
| `--journal` | 必填 | 已完成的 M5g batch_import_results.json。 |
| `--reviews` | 必填 | 本地 M6 输出复核 CSV。 |
| `--native-manifest` | 必填 | M5j 的 native_trial_manifest.csv；把复核过的 PNG 绑到 OCR 与复核证据。 |
| `--readiness` | 必填 | M5j 的 native_trial_readiness.json。 |
| `--ocr-evidence` | 无 | 可选的 M6 PaddleOCR 采集 JSON，会对照冻结复核结果校验。 |
| `--require-ocr-evidence` | `false` | 除非提供一份完整且匹配的、声明为真实的 OCR 采集，否则结果为 BLOCKED。 |
| `--ocr-source-reviews` | 无 | 当 --reviews 被改过时，原来那份冻结的、绑了 OCR 的 CSV。 |
| `--output` | 必填 | 本地 JSON 报告的写出位置。 |
| `--m6-registry` | 无 | 原始生产前登记表。 |
| `--m6-preflight-report` | 无 | 原始冻结 M6 输入预检 JSON。 |

### `scripts.summarize_m6_operator_quality`

汇总操作员填写的 M6 质量标签，并且不展开单个 SKU。

定位：内部/证据工具。

```bash
uv run --locked python -m scripts.summarize_m6_operator_quality --help
```

详细说明：[M6 评测协议](m6-real-sku-review-rubric.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--validation-report` | 必填 | （--help 未提供说明）。 |
| `--reviews` | 必填 | （--help 未提供说明）。 |
| `--output` | 必填 | （--help 未提供说明）。 |

### `scripts.verify_m6_cutout_evidence`

离线、只读地核对 M6 抠图质量证据。

定位：内部/证据工具。

```bash
uv run --locked python -m scripts.verify_m6_cutout_evidence --help
```

详细说明：[M6 评测协议](m6-real-sku-review-rubric.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--package` | 必填 | （--help 未提供说明）。 |
| `--journal` | 必填 | （--help 未提供说明）。 |

### `scripts.verify_m14_lineage`

只读交叉核对 M14 抠图、M5g 海报和 M6 审核证据。

定位：内部/证据工具。

```bash
uv run --locked python -m scripts.verify_m14_lineage --help
```

详细说明：[M6 评测协议](m6-real-sku-review-rubric.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--trial-dir` | 必填 | （--help 未提供说明）。 |
| `--source-manifest` | 必填 | （--help 未提供说明）。 |
| `--registry` | 必填 | （--help 未提供说明）。 |
| `--m5g-journal` | 必填 | （--help 未提供说明）。 |
| `--m6-package` | 必填 | （--help 未提供说明）。 |

### `scripts.assess_m6_sidecar`

把导出的 M6 操作员侧车对照冻结的本地审核包做离线检查。

定位：内部/证据工具。

```bash
uv run --locked python -m scripts.assess_m6_sidecar --help
```

详细说明：[M6 评测协议](m6-real-sku-review-rubric.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--package-dir` | 必填 | （--help 未提供说明）。 |
| `--sidecar` | 必填 | （--help 未提供说明）。 |
| `--output` | 必填 | （--help 未提供说明）。 |

## OCR

### `scripts.ocr_probe`

检查 PaddleOCR 环境；只有 `--infer` 才对一张已有图片做真实识别。

资源：不加 `--infer` 时只做诊断，不加载模型。`--infer` 会真正加载并运行本地 PaddleOCR。不带 `--image` 时失败，原文：--infer requires --image。

```bash
uv run --locked python -m scripts.ocr_probe --help
```

真实推理按 uv 工作流安装 OCR extra 和平台推理包后，用 `uv run --no-sync` 运行。

详细说明：[本地 OCR 说明](m3d-ocr-runtime.md)、[uv 工作流](uv-workflow.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--image` | 无 | 要检查的已有 PNG、JPEG 或 WEBP。 |
| `--infer` | `false` | 真正加载并在 --image 上运行 PaddleOCR。 |
| `--include-text` | `false` | 把识别出的文字和坐标写入结果（属于敏感内容）。 |
| `--output` | `data/eval_runs/ocr_probe.json` | （--help 未提供说明）。 |

### `scripts.ocr_profile`

根据已经放在本机的检测和识别目录，生成 DesignDocument OCR 配置。

资源：目录必须是绝对路径，并且事先备好。本命令不下载模型。

```bash
uv run --locked python -m scripts.ocr_profile --help
```

详细说明：[OCR 模型固定](design-ocr-offline-model-pins.md)、[Compose 部署手册](compose-deployment.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--detector` | 必填 | （--help 未提供说明）。 |
| `--recognizer` | 必填 | （--help 未提供说明）。 |
| `--model-variant` | `default` | 选择固定模型配对：`default` 保持 schema v1；`mobile` 使用 PP-OCRv5 mobile 检测/识别配对并生成 schema v2。必须提供已预置的本机模型目录，不下载模型或改变发布门禁。 |

### `scripts.render_m6_ocr_overlays`

用冻结的 M6 证据生成不覆盖原图的 OCR 复核叠加图。

资源：读取已有证据，不在本命令里跑 OCR。

```bash
uv run --locked python -m scripts.render_m6_ocr_overlays --help
```

详细说明：[M6 评测协议](m6-real-sku-review-rubric.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--package-dir` | 必填 | （--help 未提供说明）。 |

### `scripts.capture_m6_paddle_ocr`

用本地 PaddleOCR 3.x 采集 M6 证据。结果未批准，也不能单独当成质量结论。

定位：内部/证据工具。

资源：需要本机检测和识别模型目录。`--device` 默认 cpu，也可以选 gpu 或 gpu:0。

```bash
uv run --locked python -m scripts.capture_m6_paddle_ocr --help
```

手册中的采集命令使用 `uv run --locked --extra ocr`。

详细说明：[M6 评测协议](m6-real-sku-review-rubric.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--package-dir` | 必填 | （--help 未提供说明）。 |
| `--det-model-dir` | 必填 | （--help 未提供说明）。 |
| `--rec-model-dir` | 必填 | （--help 未提供说明）。 |
| `--device` | `cpu` | （--help 未提供说明）。可选值：cpu、gpu、gpu:0。 |

### `scripts.run_design_ocr_smoke`

对操作员已经隔离的本地后端做一次显式 OCR smoke。

定位：内部/证据工具。

资源：客户端不准备模型，也不负责启动服务。结果是本地观察，不是独立证明或质量验收。缺少 `--run-model` 或 `--confirm-isolated-server` 时失败，原文：explicit model execution and isolated server confirmation required。origin 必须是 `http://127.0.0.1:<端口>`，timeout 必须在 10 到 600 秒，否则原文：numeric loopback origin and timeout of 10–600 seconds required。

```bash
uv run --locked python -m scripts.run_design_ocr_smoke --help
```

详细说明：[真实 OCR smoke](design-ocr-manual-smoke.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--run-model` | `false` | （--help 未提供说明）。 |
| `--confirm-isolated-server` | `false` | （--help 未提供说明）。 |
| `--keep-approved` | `false` | 为来源漂移探测保留已审批修订，并推迟过期修订测试。 |
| `--origin` | `http://127.0.0.1:8000` | （--help 未提供说明）。 |
| `--output-dir` | 必填 | （--help 未提供说明）。 |
| `--digest-file` | 必填 | （--help 未提供说明）。 |
| `--timeout` | `180` | （--help 未提供说明）。 |

### `scripts.collect_ocr_runtime_manifest`

收集本机环境观察值。不是运行时证明，也不做推理。

定位：内部/证据工具。

```bash
uv run --locked python -m scripts.collect_ocr_runtime_manifest --help
```

详细说明：[OCR 运行环境清单](design-ocr-runtime-manifest.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--repo` | 当前工作目录 | （--help 未提供说明）。 |
| `--font` | 必填 | （--help 未提供说明）。可重复传入。 |
| `--output` | 必填 | （--help 未提供说明）。 |

### `scripts.verify_design_ocr_smoke_manifest`

把一份本地 OCR 环境清单绑到一条已校验的 DesignDocument 账本上。

定位：内部/证据工具。

资源：离线一致性检查。不是进程证明、出网证明、字体选择证明、权重证明或质量验收。

```bash
uv run --locked python -m scripts.verify_design_ocr_smoke_manifest --help
```

详细说明：[真实 OCR smoke](design-ocr-manual-smoke.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--manifest` | 必填 | （--help 未提供说明）。 |
| `--bundle` | 必填 | （--help 未提供说明）。 |
| `--expected-bundle-sha256` | 必填 | （--help 未提供说明）。 |
| `--expected-git-commit` | 必填 | 操作员观察到的检出提交；不是服务进程证明。 |
| `--output` | 必填 | （--help 未提供说明）。 |

### `scripts.verify_ocr_evidence_bundle`

对本地、未经独立证明的 OCR 证据包做离线一致性检查。

定位：内部/证据工具。

资源：模块说明写明不访问数据库、不执行模型、不访问网络，也不授予发布权限。预期摘要必须从别处取得。

```bash
uv run --locked python -m scripts.verify_ocr_evidence_bundle --help
```

详细说明：[OCR 账本对照](design-ocr-journal-comparison.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--bundle` | 必填 | （--help 未提供说明）。 |
| `--expected-sha256` | 必填 | 另行保存的 bundle 摘要。 |

### `scripts.verify_ocr_os_isolation`

只读观察手动 DesignDocument OCR smoke 的 Linux 进程隔离。

定位：内部/证据工具。

资源：不创建命名空间、不改防火墙或挂载、不启动 Uvicorn、不执行 OCR，也不建立证明。

```bash
uv run --locked python -m scripts.verify_ocr_os_isolation --help
```

详细说明：[OCR Linux 隔离观察](design-ocr-os-isolation.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--server-pid` | 必填 | （--help 未提供说明）。 |
| `--detection-model-dir` | 必填 | （--help 未提供说明）。 |
| `--recognition-model-dir` | 必填 | （--help 未提供说明）。 |
| `--output` | 必填 | （--help 未提供说明）。 |
| `--repo` | 当前工作目录 | （--help 未提供说明）。 |

### `scripts.verify_real_ocr_evidence`

校验一次真实 PaddleOCR 探测产物，以及可选的 20 张 PNG 回放产物。

定位：内部/证据工具。

```bash
uv run --locked python -m scripts.verify_real_ocr_evidence --help
```

详细说明：[GitHub 真正 OCR 推理](m3g-real-ocr-actions.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--probe` | 必填 | （--help 未提供说明）。 |
| `--image` | 必填 | （--help 未提供说明）。 |
| `--expected-platform` | 无 | （--help 未提供说明）。 |
| `--benchmark-dir` | 无 | （--help 未提供说明）。 |
| `--output` | 必填 | （--help 未提供说明）。 |

### `scripts.probe_ocr_source_drift`

对先前采集的本地 OCR bundle 做只读来源漂移探测。

定位：内部/证据工具。

资源：不在本命令里重新推理。必须带 `--confirm-isolated-server`，origin 必须是 `http://127.0.0.1:<端口>`，timeout 必须在 10 到 600 秒，否则失败，原文：isolated numeric loopback origin and timeout of 10–600 seconds required。

```bash
uv run --locked python -m scripts.probe_ocr_source_drift --help
```

详细说明：[OCR 来源漂移验证](design-ocr-source-drift-probe.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--confirm-isolated-server` | `false` | （--help 未提供说明）。 |
| `--origin` | `http://127.0.0.1:8000` | （--help 未提供说明）。 |
| `--bundle` | 必填 | （--help 未提供说明）。 |
| `--expected-sha256` | 必填 | （--help 未提供说明）。 |
| `--drift` | 必填 | （--help 未提供说明）。可选值：model、asset。 |
| `--output` | 必填 | （--help 未提供说明）。 |
| `--timeout` | `180` | （--help 未提供说明）。 |

### `scripts.reconcile_ocr_smoke`

在一次结果不明的 smoke 提交之后，观察原来的 OCR 账本。

定位：内部/证据工具。

资源：必须带 `--confirm-isolated-server`，origin 必须是 `http://127.0.0.1:<端口>`，timeout 必须在 10 到 600 秒，否则失败，原文：isolated numeric loopback origin and timeout of 10–600 seconds required。

```bash
uv run --locked python -m scripts.reconcile_ocr_smoke --help
```

详细说明：[OCR 操作账本](design-ocr-operation-journal.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--confirm-isolated-server` | `false` | （--help 未提供说明）。 |
| `--origin` | `http://127.0.0.1:8000` | （--help 未提供说明）。 |
| `--smoke-dir` | 必填 | （--help 未提供说明）。 |
| `--output` | 必填 | （--help 未提供说明）。 |
| `--timeout` | `180` | （--help 未提供说明）。 |

## 模型准备

### `scripts.model_prepare`

在 CPU 侧准备一个公开、固定修订的 Hugging Face 模型缓存。

资源：未传入 `--confirm-download` 时，脚本在访问网络前报错。不在此命令里做推理。

```bash
uv run --locked python -m scripts.model_prepare --help
```

下载不走锁定的应用依赖。手册使用独立环境：`uv run --no-project --with 'huggingface-hub==1.24.0' python -m scripts.model_prepare`。

详细说明：[模型准备](model-prepare.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `cache` | 必填 | （--help 未提供说明）。 |
| `model` | 必填 | （--help 未提供说明）。 |
| `revision` | 必填 | （--help 未提供说明）。 |
| `--min-free-bytes` | 必填 | （--help 未提供说明）。 |
| `--confirm-download` | `false` | （--help 未提供说明）。 |

### `scripts.model_snapshot`

对固定的 Hugging Face 快照做离线结构检查，可选再做内容检查。

```bash
uv run --locked python -m scripts.model_snapshot --help
```

详细说明：[模型快照检查](model-snapshot-check.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `cache` | 必填 | （--help 未提供说明）。 |
| `model` | 必填 | （--help 未提供说明）。 |
| `revision` | 必填 | （--help 未提供说明）。 |
| `--manifest` | `false` | （--help 未提供说明）。 |
| `--expected-manifest-sha256` | 无 | （--help 未提供说明）。 |

### `scripts.model_cache`

只读查看已经存在的本地模型缓存卷。

资源：通过本机 Docker 查看命名卷。不创建卷，也不据此判断模型能否装下。

```bash
uv run --locked python -m scripts.model_cache --help
```

详细说明：[模型准备容器](model-prepare-container.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--min-free-bytes` | 无 | （--help 未提供说明）。 |

### `scripts.model_smoke`

对本地 Compose 模型服务做显式冒烟检查。就绪不等于推理，响应也不是质量或来源证明。

资源：模块说明写明没有云端回退、重定向、环境代理或自动重试。`--infer` 才跑一次合成图推理。

```bash
uv run --locked python -m scripts.model_smoke --help
```

详细说明：[Compose 部署手册](compose-deployment.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `services` | 必填 | （--help 未提供说明）。可选值：generate、edit、vision。至少一个。 |
| `--infer` | `false` | 显式跑一次合成图推理。 |

### `scripts.model_switch`

由操作员在一块 GPU 上切换模型。不会自动推理。

资源：必须指定 GPU 和空闲显存下限。需要本机 NVIDIA 与 Compose 流程，见部署手册。不带 `--confirm-stopped-work` 时失败，原文：confirm all active work is finished with --confirm-stopped-work。

```bash
uv run --locked python -m scripts.model_switch --help
```

详细说明：[Compose 部署手册](compose-deployment.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `profile` | 必填 | （--help 未提供说明）。可选值：generate、edit、vision。 |
| `--gpu` | 必填 | （--help 未提供说明）。 |
| `--min-free-mib` | 必填 | （--help 未提供说明）。 |
| `--release-timeout` | `120` | （--help 未提供说明）。 |
| `--wait-timeout` | `1800` | （--help 未提供说明）。 |
| `--confirm-stopped-work` | `false` | （--help 未提供说明）。 |

### `scripts.local_model_candidate`

显式生成本地候选图或评论。不会更新海报库。

资源：`edit` 和 `critique` 必须带 `--apply` 才跑本地推理。`recheck` 只做离线像素比较。

```bash
uv run --locked python -m scripts.local_model_candidate --help
```

详细说明：[Compose 部署手册](compose-deployment.md)。

子命令：`edit`、`critique`、`recheck`。

#### `edit`

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `source` | 必填 | （--help 未提供说明）。 |
| `--prompt` | 必填 | （--help 未提供说明）。 |
| `--output` | 必填 | （--help 未提供说明）。 |
| `--mask` | 无 | 二值 PNG；白色可编辑，黑色保护。 |
| `--size` | `1024x1024` | （--help 未提供说明）。可选值：512x512、1024x1024。 |
| `--apply` | `false` | 显式运行本地推理。 |

#### `critique`

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `source` | 必填 | （--help 未提供说明）。 |
| `--apply` | `false` | 显式运行本地推理。 |

#### `recheck`

离线像素比较；不推理。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `source` | 必填 | （--help 未提供说明）。 |
| `--candidate` | 必填 | （--help 未提供说明）。 |
| `--mask` | 必填 | （--help 未提供说明）。 |

### `scripts.pinned_omni`

对生成或编辑用的本地 Omni 快照做预检。

资源：修订号来自环境变量 POSTER_GENERATE_REVISION 或 POSTER_EDIT_REVISION，不是命令行参数。没有修订号会拒绝继续。本命令没有下载开关。

```bash
uv run --locked python -m scripts.pinned_omni --help
```

详细说明：[固定 Omni 服务](pinned-omni-serving.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `profile` | 必填 | （--help 未提供说明）。可选值：generate、edit。 |

### `scripts.pinned_vision`

对可选的固定修订视觉 Compose 叠加层做只读预检。

资源：模型名、修订和可选 manifest 摘要来自环境变量 VISION_MODEL、POSTER_VISION_REVISION、POSTER_VISION_MANIFEST_SHA256，不是命令行参数。

```bash
uv run --locked python -m scripts.pinned_vision --help
```

详细说明：[固定视觉服务](pinned-vision-serving.md)。

没有命令行参数。

### `scripts.gpu_container_probe`

显式检查 NVIDIA 容器能否看见指定 GPU，可选再做一次 CUDA 计算。

定位：内部/证据工具。

资源：需要本机 NVIDIA 容器运行时和已安装的镜像。`--compute` 才做一次很小的 CUDA 计算。手册写明不访问网络、不调用付费 API。不带 `--confirm-probe` 时失败，原文：--confirm-probe is required to start the temporary GPU container。

```bash
uv run --locked python -m scripts.gpu_container_probe --help
```

详细说明：[GPU 容器探测](gpu-container-probe.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--gpu` | 必填 | （--help 未提供说明）。 |
| `--image` | 必填 | （--help 未提供说明）。 |
| `--compute` | `false` | 跑一次很小的 CUDA 张量计算。 |
| `--confirm-probe` | `false` | （--help 未提供说明）。 |

## 备份与恢复

### `scripts.data_backup`

为已经停止写入的应用数据做离线归档，并恢复到新目录。

资源：不自动停容器，不直接挂载 Docker 卷，不覆盖已有归档或恢复目录。`backup` 不带 `--stopped` 时失败，原文：stop all writers before backup; --stopped is required。

```bash
uv run --locked python -m scripts.data_backup --help
```

详细说明：[离线业务数据归档与恢复](data-backup.md)。

子命令：`backup`、`restore`。

#### `backup`

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `source` | 必填 | （--help 未提供说明）。 |
| `archive` | 必填 | （--help 未提供说明）。 |
| `--stopped` | `false` | 确认所有数据写入方已停止。 |

#### `restore`

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `archive` | 必填 | （--help 未提供说明）。 |
| `destination` | 必填 | （--help 未提供说明）。 |
| `--sha256` | 无 | 来自可信备份回执的 SHA-256。 |

### `scripts.volume_backup`

把已经静止的 Compose 数据卷导出成私有备份归档。

资源：使用本机 Docker。`--stopped` 是操作员确认，不是自动探测。不带它时失败，原文：stop all writers before export; --stopped is required。

```bash
uv run --locked python -m scripts.volume_backup --help
```

详细说明：[离线业务数据归档与恢复](data-backup.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `archive` | 必填 | （--help 未提供说明）。 |
| `--recovery-volume` | 无 | 明确指定已停止的恢复项目数据卷。 |
| `--stopped` | `false` | 确认所有写入方已停止。 |

### `scripts.volume_restore`

把归档恢复到一个新的隔离 Docker 卷，不写当前正在使用的卷。

```bash
uv run --locked python -m scripts.volume_restore --help
```

详细说明：[离线业务数据归档与恢复](data-backup.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `archive` | 必填 | （--help 未提供说明）。 |
| `volume` | 必填 | （--help 未提供说明）。 |
| `--sha256` | 必填 | 可信备份摘要。 |

### `scripts.sqlite_verify`

在私有副本上检查明确指定、且已停止写入的 SQLite 文件。

资源：结构检查通过不等于业务记录齐全。手册写明 application_recovery_verified 始终为 false。不带 `--stopped` 时失败，原文：stop all writers before verification; --stopped is required。

```bash
uv run --locked python -m scripts.sqlite_verify --help
```

详细说明：[SQLite 恢复核对](sqlite-recovery-verification.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `databases` | 必填 | （--help 未提供说明）。至少一个。 |
| `--stopped` | `false` | 确认所有写入方已停止。 |

### `scripts.recovery_cutover`

显式切换 CPU 恢复实例，不改原来的 Compose 项目。

资源：不带 `--confirm` 时失败，原文：explicit --confirm is required。

```bash
uv run --locked python -m scripts.recovery_cutover --help
```

详细说明：[离线业务数据归档与恢复](data-backup.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `action` | 必填 | （--help 未提供说明）。可选值：start、stop。 |
| `volume` | 必填 | （--help 未提供说明）。 |
| `--confirm` | `false` | （--help 未提供说明）。 |

### `scripts.recovery_smoke`

在隔离恢复卷的一次性副本上启动本地应用。

定位：内部/证据工具。

```bash
uv run --locked python -m scripts.recovery_smoke --help
```

详细说明：[离线业务数据归档与恢复](data-backup.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `volume` | 必填 | （--help 未提供说明）。 |

### `scripts.langgraph_checkpoint_compat`

用两个进程、两个版本检查已保存的 LangGraph 审核检查点能否迁移。

定位：内部/证据工具。

资源：模块说明写明不调用付费模型、不访问网络、不用生产数据，也不用临时内存检查点。

```bash
uv run --locked python -m scripts.langgraph_checkpoint_compat --help
```

详细说明：[LangGraph 检查点迁移](langgraph-checkpoint-migration.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `phase` | 必填 | （--help 未提供说明）。可选值：seed、verify。 |
| `--database` | 必填 | （--help 未提供说明）。 |
| `--manifest` | 必填 | （--help 未提供说明）。 |

## 发布/仓库检查

### `scripts.deployment_preflight`

只读的 Linux 部署预检。不拉镜像、不加载模型、不启动容器。

```bash
uv run --locked python -m scripts.deployment_preflight --help
```

详细说明：[Compose 部署手册](compose-deployment.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--profile` | `[]` | （--help 未提供说明）。可选值：generate、edit、vision。可重复传入。 |

### `scripts.check_repository_readiness`

离线检查 Git 跟踪文件是否满足公开发布前的基本卫生条件。

资源：模块说明写明这不是完整的密钥扫描，也不能证明私有仓库已经可以公开。

```bash
uv run --locked python -m scripts.check_repository_readiness --help
```

详细说明：[公开仓库与开源发布准备](open-source-release.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--root` | 当前工作目录 | （--help 未提供说明）。 |
| `--strict-public` | `false` | 只有公开发布阻断项全部解决才算通过。 |

### `scripts.verify_fonttools_notices`

核对当前安装的 FontTools 声明文件是否与锁定的 4.69.1 包一致。

定位：内部/证据工具。

资源：只读本机已安装的包，没有命令行参数。

```bash
uv run --locked python -m scripts.verify_fonttools_notices
```

不解析参数。直接运行就会检查已安装的 fonttools。

没有命令行参数。

## 其他/内部

### `scripts.verify_codex_design`

用已登录的 Codex 账号，对本地 Poster Agent 后端做一次可选验收。

定位：内部/证据工具。

资源：不带 `--run-model` 时失败，原文：--run-model is required to authorize the real model call。该开关才会使用已登录的 Codex 账号。timeout 必须在 10 到 300 秒。成功后留下待人工复核的建议，不自动发布。

```bash
uv run --locked python -m scripts.verify_codex_design --help
```

详细说明：[Codex 账号验收](codex-account-acceptance.md)。

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--run-model` | `false` | 显式使用已登录的 Codex 账号。 |
| `--base-url` | `http://127.0.0.1:8000` | （--help 未提供说明）。 |
| `--output-dir` | 必填 | 新建的本地证据目录。 |
| `--timeout` | `120` | （--help 未提供说明）。 |

## 产品集成候选补充命令

以下为内部/证据工具，按当前集成源码记录；不得视为真实 OCR、人工评审或发布授权。

### `scripts.compare_m6_reviewers`

比较两份 M6 人工复核表的一致性，不合并标签。

```bash
uv run --locked python -m scripts.compare_m6_reviewers --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--validation-report` | 必填 | 解析器未提供单独帮助说明。 |
| `--reviewer-a` | 必填 | 解析器未提供单独帮助说明。 |
| `--reviewer-b` | 必填 | 解析器未提供单独帮助说明。 |
| `--output` | 必填 | 解析器未提供单独帮助说明。 |

### `scripts.compare_template_benchmarks`

比较固定摘要的合成评测归档，不推断时延因果。

```bash
uv run --locked python -m scripts.compare_template_benchmarks --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--reference` | 必填 | 解析器未提供单独帮助说明。 |
| `--reference-sha256` | 必填 | 解析器未提供单独帮助说明。 |
| `--candidate` | 必填 | 解析器未提供单独帮助说明。 |
| `--candidate-sha256` | 必填 | 解析器未提供单独帮助说明。 |

### `scripts.preflight_m6_inputs`

生成只读 M6 输入预检报告；不证明资产权利或商品质量。

```bash
uv run --locked python -m scripts.preflight_m6_inputs --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--manifest` | 必填 | 解析器未提供单独帮助说明。 |
| `--registry` | 必填 | 解析器未提供单独帮助说明。 |
| `--output` | 必填 | 解析器未提供单独帮助说明。 |

### `scripts.prepare_m6_effort_pairs`

准备私有 M6 首次与最终审核身份对照，不推断人工耗时。

```bash
uv run --locked python -m scripts.prepare_m6_effort_pairs --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--journal` | 必填 | 解析器未提供单独帮助说明。 |
| `--first-reviews` | 必填 | 解析器未提供单独帮助说明。 |
| `--final-reviews` | 必填 | 解析器未提供单独帮助说明。 |
| `--output` | 必填 | 解析器未提供单独帮助说明。 |

### `scripts.preview_campaign`

检查本地 CampaignPlan 与商品输入，不渲染或记录审批决定。

```bash
uv run --locked python -m scripts.preview_campaign --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--plan` | 必填 | 解析器未提供单独帮助说明。 |
| `--product` | 必填 | 解析器未提供单独帮助说明。 |

### `scripts.probe_template_raster_pixels`

记录六个合成用例的 PNG 与 RGBA 指纹。

```bash
uv run --locked python -m scripts.probe_template_raster_pixels --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--compare` | 无 | 可选，两个本地/托管 JSON 报告路径。 |

### `scripts.record_template_raster_identity`

Linux 本地字体及 Cairo 原生库诊断；不构成字形或执行证明。

无命令行参数；直接运行会执行本地诊断。

### `scripts.replay_template_snapshots`

重建固定合成初始快照，不代表人工审核。

```bash
uv run --locked python -m scripts.replay_template_snapshots --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--reference` | 必填 | 解析器未提供单独帮助说明。 |
| `--reference-sha256` | 必填 | 解析器未提供单独帮助说明。 |
| `--output-dir` | 必填 | 解析器未提供单独帮助说明。 |

### `scripts.reproduce_legacy_raster`

Linux 离线旧渲染基准复现，需本地固定输入。

```bash
uv run --locked python -m scripts.reproduce_legacy_raster --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--reference-worktree` | 必填 | 解析器未提供单独帮助说明。 |
| `--freetype` | 必填 | 解析器未提供单独帮助说明。 |
| `--rgb-rule` | 必填 | 解析器未提供单独帮助说明。 |
| `--output-dir` | 必填 | 解析器未提供单独帮助说明。 |

### `scripts.run_controlled_template_benchmark`

用同一本地解释器串行运行可信且干净的固定工作树；时延仅为观察结果。

```bash
uv run --locked python -m scripts.run_controlled_template_benchmark --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--reference-worktree` | 必填 | 解析器未提供单独帮助说明。 |
| `--candidate-worktree` | 必填 | 解析器未提供单独帮助说明。 |
| `--candidate-sha` | 必填 | 解析器未提供单独帮助说明。 |
| `--output-dir` | 必填 | 解析器未提供单独帮助说明。 |
| `--rounds` | `4` | 可选 2、4、6。 |

### `scripts.run_template_brand_benchmark`

运行配对模板/品牌合成基准，要求本地固定字体与品牌注册表。

```bash
uv run --locked python -m scripts.run_template_brand_benchmark --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--output-dir` | `data/eval_runs/template_brand_benchmark` | 输出目录。 |
| `--dataset` | `regression` | 可选 regression、challenge。 |
| `--profile` | `false` | 另行执行 cProfile。 |

### `scripts.sqlite_contention_probe`

隔离 SQLite 锁竞争探测，不访问生产仓库或模型。

```bash
uv run --locked python -m scripts.sqlite_contention_probe --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--rounds` | `5` | 轮次。 |
| `--hold-ms` | `5` | 持锁毫秒数。 |
| `--payload-bytes` | `65536` | 负载字节数。 |

### `scripts.summarize_m6_effort_pairs`

汇总经重新校验的操作员申报耗时。

```bash
uv run --locked python -m scripts.summarize_m6_effort_pairs --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--journal` | 必填 | 解析器未提供单独帮助说明。 |
| `--first-reviews` | 必填 | 解析器未提供单独帮助说明。 |
| `--final-reviews` | 必填 | 解析器未提供单独帮助说明。 |
| `--measurements` | 必填 | 解析器未提供单独帮助说明。 |
| `--output` | 必填 | 解析器未提供单独帮助说明。 |

### `scripts.summarize_template_blind_review`

验证离线 A/B 审核表并汇总单个揭盲批次。

```bash
uv run --locked python -m scripts.summarize_template_blind_review --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--key` | 必填 | 解析器未提供单独帮助说明。 |
| `--review` | 必填 | 可重复提供审核表路径。 |
| `--output` | 必填 | 解析器未提供单独帮助说明。 |
| `--allow-legacy-unbound` | `false` | 仅在人工核实旧审核表来源后使用。 |

### `scripts.summarize_template_edit_study`

准备及汇总私有的编辑任务观测记录。

```bash
uv run --locked python -m scripts.summarize_template_edit_study --help
```

#### `prepare`

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--key` | 必填 | 解析器未提供单独帮助说明。 |
| `--output` | 必填 | 解析器未提供单独帮助说明。 |
| `--operator-id` | 必填 | 解析器未提供单独帮助说明。 |

#### `report`

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--key` | 必填 | 解析器未提供单独帮助说明。 |
| `--output` | 必填 | 解析器未提供单独帮助说明。 |
| `--tasks` | 必填 | 可重复提供任务记录路径。 |
| `--evidence-dir` | 无 | 本地证据目录。 |
| `--require-render-receipts` | `false` | 核对绑定的 start.png 及保留的起始/最终 PNG。 |

### `scripts.verify_controlled_template_benchmark`

核对托管 CPU 基准归档，不构成独立执行证明。

```bash
uv run --locked python -m scripts.verify_controlled_template_benchmark --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--archive` | 必填 | 解析器未提供单独帮助说明。 |
| `--archive-sha256` | 必填 | 解析器未提供单独帮助说明。 |
| `--manifest` | `Path(MANIFEST)` | 源码内固定清单路径。 |
| `--manifest-sha256` | `PIN` | 源码内固定摘要。 |
| `--candidate` | 必填 | 解析器未提供单独帮助说明。 |
| `--checkout` | 必填 | 解析器未提供单独帮助说明。 |
| `--run-id` | 必填 | 解析器未提供单独帮助说明。 |
| `--attempt` | 必填 | 解析器未提供单独帮助说明。 |
| `--rounds` | `2` | 可选 2、4、6。 |
| `--require-raster-identity` | `false` | 要求栅格身份记录。 |
| `--require-complete-raster-record` | `false` | 要求完整栅格记录。 |
| `--analyze-challenge-tail` | `false` | 分析挑战样本尾部。 |

### `scripts.verify_template_benchmark_reference`

核对新生成的合成评测记录与固定参考清单。

```bash
uv run --locked python -m scripts.verify_template_benchmark_reference --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--reference` | 必填 | 解析器未提供单独帮助说明。 |
| `--reference-sha256` | 必填 | 解析器未提供单独帮助说明。 |
| `--benchmark-dir` | 必填 | 解析器未提供单独帮助说明。 |
| `--source` | 必填 | 解析器未提供单独帮助说明。 |
| `--checkout` | 必填 | 解析器未提供单独帮助说明。 |

### `scripts.verify_template_raster_pixel_probe`

按固定回放清单核对托管像素探针归档。

```bash
uv run --locked python -m scripts.verify_template_raster_pixel_probe --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--archive` | 必填 | 解析器未提供单独帮助说明。 |
| `--archive-sha256` | 必填 | 解析器未提供单独帮助说明。 |
| `--manifest` | `docs/examples/template-replay-reference.synthetic.json` | 参考清单。 |

### `scripts.verify_template_replay`

核对回放 PNG 文件身份，不证明渲染执行或人工工作。

```bash
uv run --locked python -m scripts.verify_template_replay --help
```

| 选项 | 默认值 | 说明 |
| --- | --- | --- |
| `--reference` | 必填 | 解析器未提供单独帮助说明。 |
| `--reference-sha256` | 必填 | 解析器未提供单独帮助说明。 |
| `--render-dir` | 必填 | 解析器未提供单独帮助说明。 |
