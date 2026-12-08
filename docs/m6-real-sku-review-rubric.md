# M6 真实 SKU 质量验收量表（人工离线）

关联 [Issue #31](https://github.com/musuntana/poster-agent/issues/31)。本文件是**待执行的评测协议**，不代表真实 SKU、真实 OCR 或产品质量已通过验证。

## M14→M5g→M6 来源链只读验证（M15）

使用固定的原图与授权登记、已成功执行的 M14 `cutout_trial.json`、M5g `batch_import_results.json` 和 M6 `m6_review_package/`，运行下面的命令。验证器逐 SKU 重读实际图片文件和创建凭据，检查 M14 输出清单与 M5g 输入 SHA-256 相同，再重放 M6 方形图片与 4:5 原生导出，校验其 SHA 和人工审核表的身份关系。所有文件保持原样，且不会启动模型、OCR 或付费服务。

```bash
uv run --locked python -m scripts.verify_m14_lineage \
  --trial-dir data/eval_runs/u2netp_trial_001 \
  --source-manifest data/real_trial/real_skus.csv \
  --registry data/real_trial/m6_cohort_registry.csv \
  --m5g-journal data/eval_runs/m5g_trial_001/batch_import_results.json \
  --m6-package data/eval_runs/m5g_trial_001/m6_review_package
```

完整来源链达到 `LINEAGE_VERIFIED_REVIEW_PENDING` 时，请继续人工逐图审核、真实 OCR 运行和授权复核。手工 PASS 由审核员声明，验证报告将状态区分为操作员声明、拒绝或待审核，固定保留 `model_runtime_attested=false` 与 `quality_accepted=false`。这项检查聚焦跨阶段字节一致性和可恢复性；独立可信的模型执行证明及真实商品质量验收仍需要额外证据。

## Mac M1 本地 u2netp 真实 20 SKU 抠图试验（M14）

本地生成和技术评测可以省略授权登记与审核人。M14 CLI 默认使用 `--purpose technical_evaluation`，未提供登记表时自动记录 `UNVERIFIED`；原图与模型 SHA 校验仍执行。本文以下授权 cohort 示例属于正式验收准备，应显式加 `--purpose quality_acceptance`。仅有图片目录时可使用 [图片目录技术评测入口](technical-evaluation.md)，自动创建最小登记表、生成海报并单独保存技术检查结果。

使用隔离的 CPU rembg CLI 环境（推荐 Python 3.12），预装 `u2netp.onnx` 到 `$POSTER_CUTOUT_REMBG_HOME/models/u2netp/u2netp.onnx`。参照 [rembg 官方文档](https://github.com/danielgatis/rembg) 核对 CLI `rembg i -m u2netp` 与模型缓存位置。操作者须自行验证权重的可信来源和供应链摘要，固定 `POSTER_CUTOUT_MODEL_SHA256`，并确保项目进程能在 PATH 中找到独立环境的 `rembg`。运行器阻断旧环境变量 `U2NET_HOME` 劫持选择，且只走本地模型和本地图片。

```bash
# 在仓库根目录执行（不自动下载模型，也不发送私有素材）
export POSTER_CUTOUT_REMBG_HOME="$HOME/.rembg"
shasum -a 256 "$POSTER_CUTOUT_REMBG_HOME/models/u2netp/u2netp.onnx"
# 将人工核对过可信来源的 SHA-256 填入下面变量
export POSTER_CUTOUT_MODEL_SHA256='<已核验的64位SHA256>'

# 数据目录在 .gitignore 中；先填好授权登记表里的 AUTHORIZED/来源哈希/独立SKU审核
uv run --locked python -m scripts.local_cutout_cohort \
  --purpose quality_acceptance \
  --manifest data/real_trial/real_skus.csv \
  --registry data/real_trial/m6_cohort_registry.csv \
  --output-dir data/eval_runs/u2netp_trial_001

# 清单/授权/模型全部就绪时，主动进行 20 SKU 本地推理
uv run --locked python -m scripts.local_cutout_cohort \
  --purpose quality_acceptance \
  --manifest data/real_trial/real_skus.csv \
  --registry data/real_trial/m6_cohort_registry.csv \
  --output-dir data/eval_runs/u2netp_trial_001 --apply

# 只读验证已完成的生成账本、原图、抠图 PNG 和 M5g 清单
uv run --locked python -m scripts.local_cutout_cohort \
  --purpose quality_acceptance \
  --manifest data/real_trial/real_skus.csv \
  --registry data/real_trial/m6_cohort_registry.csv \
  --output-dir data/eval_runs/u2netp_trial_001 --verify
```

失败后首先检查 `cutout_trial.json` 中的 `FAILED` 行；确认本地模型/图片后再显式加 `--apply --retry-failed`。已标记 `COMPLETED` 的 SKU 会先核对原始输入、候选 PNG 和像素指标，然后原样复用。孤立 PNG、模型摘要变化、授权登记被修改都会阻断续跑，保留目录供人工对账。完整成功后，使用 `data/eval_runs/u2netp_trial_001/manifest_with_cutouts.csv` 作为 M5g 批量导入清单；之后沿用现有 M6 审核包生成和本节的原图/抠图对照审核。

请把 `cutout_trial.json` 理解为本地程序记录：其中的 SHA、命令类型和系统信息便于核对复现，缺少可信独立执行环境认证。因此固定保留 `model_runtime_attested=false`、`real_model_quality_verified=false`。请勿把测试中 mock 生成的透明 PNG 作为真实 u2netp 推理结果，也不要把试验素材提交到公开 Git 仓库。

## 网页逐 SKU 抠图人工复核与历史（M16）

在本机工作台打开已完成的网页批次，准备 M6 审核包后点击「逐 SKU 检查商品抠图」。逐一查看原图及棋盘底抠图对照，结合机器风险提示填写主体完整性、透明边缘、包装和品牌标识的 PASS/FAIL，再选择人工总评和审核员标识；任意维度 FAIL 时填写具体问题。保存后自动记录 UTC 时间，之前的审核 CSV 会保留在审核包的私有 `_m6_cutout_review_history/<sha256>.csv`。审核 CSV 的 SHA-256 提供并发防护，若另一浏览器标签已经保存，当前操作将收到 409 冲突，需重新加载核对后再次保存。

通过 `GET /api/batches/<batch_id>/m6-cutout-review` 可查看只读审核列表；`GET /api/batches/<batch_id>/m6-cutout-review/<sku_id>/comparison` 返回已验证对照 PNG；`POST /api/batches/<batch_id>/m6-cutout-review` 只允许更新当前 SKU 的人工审核字段。三种接口均使用现有本地网络限制和批次凭据门禁。下载 M6 ZIP 会包含最近一次有效的人工 CSV，`verify_m6_cutout_evidence` 可重新核对；原始图片和机器指标继续保持冻结。操作员标记 PASS 仍需独立的授权、真实模型执行、OCR 与商品质量验收。

## 抠图候选的补充人工证据（M13）

M6 准备包现在会额外产生 `m6_cutout_evidence.json`、`m6_cutout_reviews.csv`，以及每个实际使用抠图候选的 `images/<sku>-cutout-comparison.png`。左侧始终是原商品图，右侧是透明主体在棋盘背景上的实际像素。自动指标包括主体覆盖率、边缘接触比例、连通组件数量、半透明比例和原图保留区域 RGB 差异，全部只用于人工优先级；可视化呈现不推断商品真实性或切图质量合格。

完成审核表时必须独立核对 subject_integrity_review（主体完整性）、edge_artifact_review（边缘与残影）、brand_mark_review（品牌与包装细节）；使用 PASS/FAIL，标记 reviewer_alias 和 UTC reviewed_at_utc，填写 human_accept。完整证据验证命令：`python -m scripts.verify_m6_cutout_evidence --package data/.../m6_review_package --journal data/.../batch_import_results.json`。要求 20 个独立 SKU，且验证会重读执行凭据、原始 PNG、抠图、对照图并重新计算诊断指标。断言是操作员声明，模型运行的真实 ONNX 来源需另行记录和独立验收；不要把此证据作为审核通过或实际运行真实性。

## 1. 样本冻结

- 至少 20 个**不同 SKU**，每个 SKU 有合法使用的商品图片及可选 Logo；同 SKU 的多次生成不增加独立样本数。
- 覆盖：透明/复杂背景、浅色/深色包装、长短中文标题、整数/小数价格、带/不带原价、不同 CTA 长度。
- 在本机保存 cohort CSV、图片和批次账本；不得提交客户素材、SKU 标识、图片路径、原始标注或密钥到 Git。
- 在执行前冻结 SKU 列表、生成参数和评分口径。记录批次账本 SHA-256、版本 ID、输入图片 SHA-256、输出图片 SHA-256。
- 同一 SKU 的方形和原生 4:5 分开审核；**统计独立 SKU 数时不可将两个尺寸算作两个 SKU**。

### M5g 生成清单与 M6 cohort registry 必须分开

**1. M5g 生成清单**：使用 [M5g 清单模板](../evals/templates/real_sku_cohort_template.csv)，复制到本地 `data/real_trial/real_skus.csv`，将授权素材放在同一目录的 `images/` 下。它必须严格遵循 `scripts.real_sku_batch` 的既有 schema；不要添加 M6 元数据列，因为导入器会拒绝不支持的列。

| 字段 | 约束 |
| --- | --- |
| `sku_id` | 必填；2–64 位 ASCII 字母、数字、下划线或短横线；批次内唯一 |
| `product_image` | 必填；相对 CSV 所在目录的本地 PNG/JPG/WEBP 路径 |
| `title` / `price` | 必填；由现有 `PosterSpec` 规则校验 |
| `original_price` / `subtitle` / `cta` / `style` | 可选；留空时使用现有默认值或不显示原价 |
| `logo_image` | 可选；有授权的本地 Logo 相对路径 |
| `background_mode` | **禁止出现在 CSV 中**；M5g 强制使用本地免费背景 |

模板只有表头，不能直接执行 `--apply`。填入至少 20 个不同 SKU 后，先运行 M5g 默认预检，再在检查通过后显式执行 `--apply`。

**2. M6 cohort registry**：使用 [M6 cohort 注册表模板](../evals/templates/m6_cohort_registry_template.csv)，另存为本地 `data/real_trial/m6_cohort_registry.csv`。这是人工治理清单，**不混入 M5g 生成清单**；必须恰好每个 SKU 一行，且 `sku_id` 集合与 M5g CSV、完成账本的 `expected_sku_ids` 完全一致。

| 字段 | 约束 |
| --- | --- |
| `cohort_id` | 同一批次使用稳定 ID |
| `sku_id` | 与 M5g 清单逐项匹配；不同版本不增加 SKU 数 |
| `product_category` / `product_family_id` | 记录商品类别与同系列/近似变体分组，防止样本集中于少数商品家族 |
| `variant_or_packaging_condition` | 记录图片/包装条件，例如透明背景、白底、包装图、复杂中文价签 |
| `source_asset_authorization_status` | 仅允许 `AUTHORIZED` 才能进入评测；`PENDING/NOT_AUTHORIZED` 必须停止 |
| `authorization_evidence_ref` | 指向本地授权记录的内部引用；不要把授权文件、客户合同或隐私信息提交 Git |
| `logo_authorization_status` | `AUTHORIZED` 或无 Logo 时的 `NOT_APPLICABLE`；其它状态阻塞批次 |
| `source_image_sha256` | 填入并核对 M5g 账本中对应 SKU 的 64 位十六进制源图摘要 |
| `distinct_sku_verified` | 人工核对后填写 `YES/NO`；不能仅凭不同 ID 就宣称独立 SKU |
| `duplicate_source_image_reviewed` | 人工检查重复/近似源图并填写 `YES/NO`；重复图可以保留，但须在汇总中报告 |
| `reviewer_alias` / `notes` | 审核员代号与简短说明；不填写敏感客户信息 |

`authorization_evidence_ref` 对已授权素材必须非空，但只写本地授权记录的路径/编号，不复制授权文件内容。cohort registry 是人工维护的治理记录；现有脚本不会自动验证其真实性，它不是签名来源证明。

### M5g 原始输入与已有账本的漂移门禁（PA-PERF-05I）

M5g CLI 与 Web 导入均限制清单为 1 MiB。M5g 预检只从同一份有界 CSV 字节快照计算 SHA-256 并解析记录，拒绝
非法编码、错误列数以及超过 1 MiB 的清单。M6 在验证既有批次时重新执行
预检，逐 SKU 核对原图、Logo、可选抠图和完整请求摘要与 M5g journal。
即使 CSV 文本和历史输出保持不变，替换原图或 Logo 等输入也会阻断验收。
准备评审包和最终校验均拒绝两次读取间发生变化的账本；请恢复冻结输入或开始新批次，不能通过改写账本补救。

M6 报告增加 `m5g_input_identity`（`MATCHED` / `BLOCKED`）和
`matched_m5g_input_count`。不一致的 SKU 仍保留在预期输出分母中；
不得通过重写历史 journal 或摘要来消除不一致。该输入身份比较不绑定依赖
目录路径的幂等键；迁移证据目录时仍需满足其余产物路径门禁。该门禁不执行 OCR、
不检查人工授权声明的真实性，也不代表真实商品质量通过。

### 正式试验的生成前登记门禁（PA-PERF-05J）

先填充 M5g 清单和 M6 登记表，暂用同一个非空的 cohort ID。执行只读输入门禁：

```bash
uv run --locked python -m scripts.preflight_m6_inputs \
  --manifest data/real_trial/real_skus.csv \
  --registry data/real_trial/m6_cohort_registry.csv \
  --output data/real_trial/m6_input_preflight.json
```

该命令复用 M5g 实际源图解码、路径、SKU 和规格校验，以及最终 M6 的登记字段规则。
要求至少 20 个 SKU、完整授权声明、登记覆盖、源图摘要匹配和人工独立性复核；
重图和覆盖不足的提醒保留在报告中。仅当返回 `READY_FOR_LOCAL_BATCH`
时再由操作者考虑显式执行 M5g `--apply`。它不是对普通技术试验的强制门禁，
不证明声明真实，也不调用任何模型。格式错误会拒绝执行；含有效输入但存在
登记缺口的报告返回 `BLOCKED` 并保留预期 SKU / 输出分母。

正式本地试验应使用同一份登记表和预检报告执行 M5g 计划，然后在人工确认授权后加上 `--apply`：

```bash
uv run --locked python -m scripts.real_sku_batch \
  --manifest data/real_trial/real_skus.csv \
  --output-dir data/eval_runs/m6_real_sku_batch_001 \
  --m6-registry data/real_trial/m6_cohort_registry.csv \
  --m6-preflight-report data/real_trial/m6_input_preflight.json
```

两个 M6 参数必须同时提供。生成前使用同一份 M5g 已校验输入重新计算登记规则和
完整报告，不接受旧报告、伪造通过状态或登记内容漂移。计划及正式执行账本中的
`m6_preflight` 记录原报告、原登记和完整请求集合的 SHA-256。首次创建 API 请求之前
写入未完成的正式账本，防止进程中断后丢失绑定。续跑必须提供
同一报告原始字节及登记文件；不得省略参数，也不得将已开始的普通技术批次追认为
正式 M6 批次。未提供两个 M6 参数的普通技术试验保持旧行为。此绑定不认证授权真伪，
也不能证明底层幂等 API 返回的海报是否是本次新生成；需要新生成时使用新清单路径和新目录。

保存生成前的报告，不覆盖历史记录。完成 M5g 后，最终 registry 的
`cohort_id` 必须改为由当前 journal SHA-256 派生的 `m6-<12位摘要>`，
保留原先的登记表副本，其他登记字段内容不得更改。正式账本的最终
`validate_m6_cohort` 命令必须在现有参数之外追加
`--m6-registry <原登记表>` 和 `--m6-preflight-report <原预检报告>`。
最终 `--registry` 则指向使用 journal 派生 ID 的登记表。
最终门禁重新核对原始预检报告、原登记 SHA-256、完整请求集合和最终登记内容，
并记录 `m6_preflight_binding=MATCHED_FROZEN_INPUTS` 与两个原始文件摘要；
缺失、漂移或摘要不一致为 `BLOCKED`。旧技术账本保持传统元数据门禁，
但报告标记 `NOT_RECORDED`，禁止事后补写绑定追认为正式试验。
前置与最终 M6 报告中的 `m5g_request_set_sha256`
应一致（完整请求摘要集合的稳定哈希，含源图、Logo、抠图及生成参数）；
若不一致，停止并核对冻结素材，而非更新旧报告。前置报告不是签名授权、
真实 OCR、视觉质量、人工耗时或生产放行证据。

### M6 每个输出的人工评审工作表

使用 [M6 输出评审模板](../evals/templates/m6_output_review_template.csv)，另存为本地 `data/real_trial/m6_output_reviews.csv`。每个 SKU 必须恰好有方形与原生 4:5 两条记录，分别使用 `variant_id=square` 与 `variant_id=feed_4x5_native`；`source_version` 指向原 poster 的版本号，原生 4:5 不虚构独立版本 ID。

- `output_image_sha256` 必须是人工实际检查的那张 PNG 的 SHA-256；`output_image_path` 只填本地路径。
- 组合键 `(cohort_id, sku_id, variant_id)` 必须唯一；每个 SKU 恰好一条 `square` 和一条 `feed_4x5_native` 记录。`reviewed_at_utc` 使用 UTC ISO 8601 时间。
- 如果预期尺寸无法生成/导出，仍保留该 SKU×variant 行；`output_image_path` 和 `output_image_sha256` 留空，`overall_accept=UNVERIFIED`，并在 `overall_reason` 写明 `OUTPUT_MISSING` 或 `EXPORT_FAILED`。该缺失输出仍计入应有输出分母，不可删行。
- `source_product_sha256` 与 `request_sha256` 从 M5g 账本抄录，`spec_sha256` 对应该版本的 `vN.json`。
- 方形行的 `source_square_image_sha256` 等于该方形输出 SHA；原生 4:5 行填写其源方图 SHA（应与原生导出响应的 `x-source-image-sha256` 一致）。
- 字段状态使用 `PASS/FAIL/UNVERIFIED`；冻结规格中没有副标题时，`subtitle` 必须填 `N/A`；没有原价时，`original_price` 和 `original_price_position` 都必须填 `N/A`。不适用字段不进入分母；反过来，规格中存在的字段不得填 `N/A`。旧工作表如误填，仅可更正人工表中的不适用标签并重新校验，不得修改冻结的图片或规格。`overall_accept` 必须由人工明确选择 PASS/FAIL/UNVERIFIED，不得仅由字段状态自动代替；FAIL/UNVERIFIED 必须填写 `overall_reason`。
- 此工作表是 M6 的每输出人工验收与整体放行记录，不是现有 M3c/M5c API schema，也不能直接喂给 M5j。M5c 原生 4:5 标签仍用于既有 OCR 评分；评分前须核对它与工作表中的同一字段/图片哈希一致。

所有模板都只有表头，不能直接作为有效批次执行。填充的 cohort registry、M5g CSV、输出评审表、素材、账本和人工/OCR 证据都应留在本机；仓库只保存无真实数据的 schema 模板。正式评分前冻结 registry 与评审表 CSV，并分别记录 SHA-256。

## 2. 标注字段和标准

M5c 现有原生 4:5 审核界面保存的原始值是 `correct`、`defective`、`unsure`，不是本协议的汇总状态。汇总时统一映射为 `correct → PASS`、`defective → FAIL`、`unsure → UNVERIFIED`；保留原始 JSON/CSV，不修改现有接口契约。

| M5c 字段 | PASS 的必要条件 | FAIL 示例 |
| --- | --- | --- |
| `sku_integrity` | 商品主体完整，无明显变形；核心包装与品牌识别信息保留 | 主体被裁切/变形、关键包装信息被遮挡 |
| `text_legibility` | 整体文字对比度足够，大小和层级可读 | 文字模糊、低对比、拥挤到无法辨认 |
| `composition` | 商品与文字无明显碰撞，主要信息层级清楚 | 文案遮挡商品、布局严重拥挤或关键区域被裁切 |
| `title` | 与冻结 Brief 一致，文字完整、无错字且可读 | 数字/字词错误、漏字、截断 |
| `subtitle` | 若规格包含副标题，则内容与 Brief 一致且完整可读 | 文案不符、漏字、截断或与其它元素重叠 |
| `price` | 活动价金额准确，且视觉位置/层级符合规格 | 金额错误、缺失、位置错位或容易误认成原价 |
| `original_price` | 若规格包含原价，则金额准确且与活动价层级清晰 | 原价错误、原价冒充活动价、位置/划线关系混乱 |
| `cta` | CTA 与规格一致、完整可读、不遮挡商品 | 文案错误、缺失、截断或重叠 |

`subtitle` 为空或没有原价时，M5c 不会要求标注对应字段；这属于不适用，不应伪造一条 PASS。当前 M5c 没有独立的 `logo_brand` 或 `overall` 字段：Logo/品牌问题记录在 `sku_integrity` 或 `composition` 的人工理由中。M6 输出评审表中的 `price_position` 与 `original_price_position` 是额外的人工位置诊断字段；它们不属于现有 M5c API schema，也不单独参与 M5j OCR F1 计算。M6 的 `price` / `original_price` 仍记录整个价签字段是否正确（包含金额、位置与层级），位置子字段用于定位失败原因。

M6 输出评审表中的 `overall_accept` 是**单独的人工作出的整体接收/拒绝判断**，不能用字段规则自动代替。可额外计算 `derived_overall_from_fields` 作为一致性诊断：任一适用关键字段 FAIL 则派生 FAIL；所有适用字段均 PASS 则派生 PASS；其余为 UNVERIFIED。它不能覆盖人工 `overall_accept`；两者不一致时必须计数、复核并记录理由。若只由一位审核员标注，应明确报告限制；多个审核员分别导出、分别计分，不把分歧合并成未经验证的“专家共识”。人工的 UNVERIFIED 与 OCR 未运行/失败是两类不同缺口，必须分开统计。

### M6 离线审核包（复用已有导出接口）

M5g `--apply` 完成后，可先以只读模式检查批次，再显式生成待审核文件。**不会重新调用付费模型，也不会自动标记人工通过。** 执行目录只能使用全新路径，防止覆盖已有人工评审和图片。

```bash
uv run --locked python -m scripts.prepare_m6_review \
  --journal data/eval_runs/m6_real_sku_batch_001/batch_import_results.json \
  --output-dir data/eval_runs/m6_review_package_001

uv run --locked python -m scripts.prepare_m6_review \
  --journal data/eval_runs/m6_real_sku_batch_001/batch_import_results.json \
  --output-dir data/eval_runs/m6_review_package_001 \
  --apply
```

默认模式严格使用 M5g 账本记录的原始海报版本（当前为 v1），不读取后续编辑的 latest 指针；若原始版本缺失或损坏，则保留缺失输出记录，不回退。导出前核对原始产品、背景、v1 PNG、规格及可选 Logo/抠图与原始执行凭据。脚本复用原生 4:5 导出函数，不启动第二个 FastAPI 工作进程，不修改海报或生成新版本。输出包含 `images/`、`m6_cohort_registry.csv`、`m6_output_reviews.csv`、`m6_preparation.json` 及抠图诊断文件。

**修正后的独立复评包（同一 cohort，不覆盖首轮）**：先在任何编辑前用默认模式导出首轮，记录实际人工判断和主动审核时间；保留原始文件。编辑完成后，暂停编辑，通过同一原始 M5g journal、全新目录显式选择最新已发布版本：

```bash
uv run --locked python -m scripts.prepare_m6_review \
  --journal data/eval_runs/m6_real_sku_batch_001/batch_import_results.json \
  --output-dir data/eval_runs/m6_review_corrected_001 \
  --review-latest --apply
```

默认仍为 `review_version_policy=BATCH_PINNED`，显式模式标记 `LATEST_PUBLISHED_PER_SKU`。复评包对同一 SKU 一次选定已发布版本并用于两版式，未编辑的 SKU 保持原版本；仍验证原 M5g 产物凭据，不接受 v1 缺失/篡改，也不会回退或自动选择孤立文件。若导出期间检测到版本或数据变化，两版式均保留缺失、未审核行；停止编辑后使用新目录重新准备。抠图诊断仍针对原始 M5g 素材及版本。该 CLI 选项不改变网页默认行为。

复评使用新包的图片和 CSV 重新采集真实 OCR，运行 M5c 人工复核、M5j `--batch-journal` 审计与评分、严格 M6 门禁；仍使用原始 manifest、journal、登记及预检绑定。不得复用首轮 OCR/人工标签，不绕过最新版本要求。两个包的同一 cohort/请求摘要及前后图片、规格哈希用于逐 SKU×版式记录修正时间和次数。包本身只证明本地技术快照，不能证明人工评审、实际修正耗时、OCR 推理或发布质量；历史版本的独立 M5j 评分仍不受支持。

- `cohort_id` 根据完整 M5g batch journal 的 SHA-256 自动生成（`m6-` 加前 12 位），同一批次草稿可保持一致；若账本变化，ID 也随之变化。初始 `source_asset_authorization_status=PENDING`、`distinct_sku_verified=NO`，不能代表授权或商品独立性得到确认；需人工依据本地证据填写。
- 两种尺寸都预填 `overall_accept=UNVERIFIED`、`overall_reason=NOT_REVIEWED`，审核员与时间为空，绝不伪造人工结论。
- 某个 4:5 生成失败时仍保留对应输出行，图片路径与哈希为空，原因填 `EXPORT_FAILED:HTTP_422` 等；修复并生成新批次审核包前，不允许从分母删除该 SKU。
- 生成的 CSV 与图片放在**同一目录**下，评审表中图片路径相对 CSV；不要单独移动 CSV。生成的 CSV 仍是草稿，后续应在此基础上填写人工判断、运行 M5j 和本地 M6 证据门禁。
- 目录位于 `data/eval_runs/` 并被 Git 忽略。不要把图片、填充后的 CSV、源路径和授权证明提交到公开仓库。

**M6 报告不可覆盖发布：** 最终验证报告会先写入同目录私有临时文件，写入完成后再以文件系统排他创建语义发布。即使另一个本地进程在路径预检之后抢先写入同名报告，也不会被本次运行覆盖；临时文件在失败时清理。仍建议每次试验使用唯一的报告输出路径，不要把本地 JSON 的生成视为可信签名或业务质量证明。

**OCR 检测框与价格位置复核：** M6 的 PaddleOCR 3.x 采集现在保留每条 `rec_texts` 的置信度及对应像素矩形 `bbox=[x_min,y_min,x_max,y_max]`（方形 1024×1024，原生 4:5 为 1080×1350），识别输出同时支持官方 `Result.json` 的 `res` 包装。越界、反向、非数值或与识别文字数量不匹配的检测框会使采集失败，并且不发布不完整 OCR JSON。OCR 未提供 `rec_boxes` 时每行 `bbox=null`，不会根据文本臆造位置；仍可采集文本以供人工判断。

严格 M6 校验支持旧版无检测框的 JSON，但会校验新版每个 `bbox` 对应的画布尺寸，报告 `ocr_capture_positioned_line_count` 与 `ocr_capture_unlocated_line_count`。若存在未定位文字，则显示警告。**这些是坐标记录与范围的检查，不是价格正确或价格区域正确的评分。** 原有 M3/M4 价格区域判定有特定模板范围，不可将方形范围直接用于 4:5。

**OCR 证据 JSON 重复字段拒绝：** M6 只读校验会在完整解析阶段拒绝任何层级的重复 JSON 键，包括顶层 `automatically_accepted`、`model_digests` 内的 SHA-256 与 OCR 行的 `confidence`。不允许使用“后一个字段覆盖前一个字段”的解析方式绕过冻结证据的歧义检测；修复后的校验仍只是本地结构与哈希一致性检查，**不能证明真实 PaddleOCR 执行或质量验收**。


### 网页人工审核草稿转换为 CSV（操作员交接）

逐 SKU 核对并暂存两种版式的人工标签后，可点击「下载人工评审 CSV 草稿」。浏览器先复用 `POST /api/batches/{batch_id}/m6-review-sidecar` 校验当前草稿，再使用 `POST /api/batches/{batch_id}/m6-review-sidecar/worksheet` 将**已保存、可重检的 JSON 侧车**转换为独立下载文件 `m6-operator-worksheet-draft.csv`。服务再次检查冻结审核 CSV、OCR 声明和图片哈希，只复制匹配 SKU×版式的原始版本/图片指纹；未填写的版式继续保留 `UNVERIFIED`，不删除分母，也不会覆盖原始 `m6_output_reviews.csv`。导出文件中的审核时间有意保持空白，不冒充实际检查时间。

**此 CSV 不可直接当作 M6 验收合格的报告。** 操作员需手工核对标签、授权、原图和准确的 UTC 审核时间。编辑本地 CSV 会改变原先 OCR 绑定的审核表 SHA-256，因此不能把旧 OCR JSON 强行当作修改后 CSV 的匹配证据；进入最终严格门禁前必须有与正式审核表一致的重新采集或独立认可的重新绑定证据。导出端点只产生本地 HTTP 响应，不写入审核包，也不认证审核员身份、证明 OCR 实际运行或发放发布许可。工作表 CSV 对操作员原因字段做了防电子表格公式执行转义；输入源和产物仍需按本地私有资料处理。

### 人工终稿与 OCR 原始冻结表分离验收

正式人工填写的 `reviewed_at_utc`（真实 UTC 审核时间）及标签可能改变 CSV 字节。不要编辑已绑定 OCR 证据的原始 `m6_output_reviews.csv` 或修改 OCR JSON 里的 `reviews_csv_sha256` 来伪造一致性。使用 `--reviews` 指向完成复核的工作表，使用 **`--ocr-source-reviews`** 指向 OCR 采集时的原始冻结表，并同时提供对应 `--ocr-evidence` 与 `--require-ocr-evidence`。例如：

```bash
uv run --locked python -m scripts.validate_m6_cohort \
  --manifest data/real_trial/real_skus.csv \
  --registry data/real_trial/m6_cohort_registry.csv \
  --journal data/eval_runs/web_batches/<BATCH_ID>/batch_import_results.json \
  --reviews data/real_trial/reviewed_final.csv \
  --ocr-source-reviews data/eval_runs/web_batches/<BATCH_ID>/m6_review_package/m6_output_reviews.csv \
  --ocr-evidence data/eval_runs/web_batches/<BATCH_ID>/m6_review_package/m6_paddle_ocr_evidence.json \
  --require-ocr-evidence \
  --native-manifest data/eval_runs/m6_native_trial_001/native_trial_manifest.csv \
  --readiness data/eval_runs/m6_native_trial_001/native_trial_readiness.json \
  --output data/eval_runs/m6_validation_manual_001/report.json
```

双快照门禁逐项比较 cohort、SKU、版式、poster ID、源版本、商品/请求/规格哈希和图片文件路径与 SHA-256，仅允许审核员代号、十项检查、总体判断与原因、UTC 审核时间变化。人工 CSV 即使下载到其他目录，其中的相对图片路径也必须以**原始 OCR 冻结表的目录**解析；不能将输出重新指向新图片。分母不因漏审而减少。报告分别记录 `input_sha256.output_reviews` 与 `input_sha256.ocr_source_reviews`，并显示 `ocr_source_binding=MATCHED_IMMUTABLE_FIELDS`（或 `BLOCKED`）。

单快照旧调用保持原行为：`--ocr-source-reviews` 不提供时，严格 OCR JSON 必须与 `--reviews` 自身的 SHA-256 完全一致。**绑定通过仅表示本地可编辑文件的身份与哈希匹配，不证明人工身份、真实 OCR 推理、商品授权或发布质量**；M6 元数据报告 `PASS` 也不是投放许可。

### 匿名人工质量汇总（不公开真实 SKU）

完成本地 M6 全量证据校验（包含 `--require-ocr-evidence`）并得到 `status=PASS` 的证据**元数据报告**后，使用原先校验过的最终人工 CSV 生成单独汇总：

```bash
uv run --locked python -m scripts.summarize_m6_operator_quality \
  --validation-report data/eval_runs/m6_validation_manual_001/report.json \
  --reviews data/real_trial/reviewed_final.csv \
  --output data/eval_runs/m6_validation_manual_001/operator_quality_summary.json
```

这个命令不会打开商品图片、执行模型推理或使用网络。它验证最终 CSV 的 SHA-256 与 M6 报告完全一致、两版式的 SKU 分母不缺失、OCR 声明与冻结源已匹配，再统计人工标注的四类结果（PASS、FAIL、UNVERIFIED、适用字段 N/A）。报告汇总方形与原生 4:5 各自的人工通过和已判定覆盖比例、每个字段的状态，以及同一 SKU 两版式都被标记 PASS 的数量和占比。字段分母排除 N/A，但保留 UNVERIFIED；整图和配对分母始终保留全部预期输出。

输出文件不包含 SKU ID、路径、商品名称、审核员代号、人工备注或原始 OCR 内容，只包含汇总计数、比例与输入哈希。汇总 `status=OPERATOR_LABELS_ONLY_NOT_ATTESTED`，明确标记未独立验证的人工声明；即使 SKU 数达到 20，也不能自行断言素材确已授权、OCR 真正运行或海报质量合格，更不是投放许可。任一证据不一致或输出文件已存在时会拒绝生成或覆盖，原始数据不变。

匿名汇总保留正式生成前绑定状态 `m6_preflight_binding`。若为
`MATCHED_FROZEN_INPUTS`，还要求至少 20 SKU、完整 M5g 输入身份覆盖及原登记、
原预检报告、请求集合三个有效摘要，并将摘要带入汇总。旧报告或未绑定技术批次
标为 `NOT_RECORDED`；状态为 BLOCKED、未知或摘要不完整时拒绝汇总。
该状态仍只是本地证据一致性，不是正式执行时间或授权的独立证明。

**首轮通过率与人工修正成本单独测量。** 当前汇总只统计最终审核版本的标签，
明确输出 `first_pass_quality_measured=false` 和
`human_correction_effort_measured=false`。正式试验时应在首次修改前冻结
两版式的图片/规格摘要和人工首轮判断，逐 SKU×版式记录实际人工审核秒数、
实际修正秒数及修正次数（未测留空，不填写 0）；修正完成后保留最终摘要
与判断。不把 OCR/模型推理、排队等待或机器渲染时间算作人工修正时间，
不从审核 UTC 时间戳或最终 PASS 倒推耗时。先报告 40 张应测输出的覆盖率
和首轮通过率，再报告有实际记录的人工修正时间中位数与总量；缺失观测
必须单列。当前工具不采集或认证这些人工时长。

**生成私有前后快照配对登记 CSV。** 实时记录人工测量后，可将首轮和修正后
的独立审核包绑定到同一原始 M5g journal，避免手抄图片或规格摘要：

```bash
uv run --locked python -m scripts.prepare_m6_effort_pairs \
  --journal data/eval_runs/m6_real_sku_batch_001/batch_import_results.json \
  --first-reviews data/eval_runs/m6_review_package_001/m6_output_reviews.csv \
  --final-reviews data/eval_runs/m6_review_corrected_001/m6_output_reviews.csv \
  --output data/eval_runs/m6_effort_001/effort_pairs.csv
```

在停止编辑并使用同一渲染环境的前提下，命令要求首轮 v1、终稿当前已发布
版本、两份独立目录、原始执行凭据与完整 SKU×版式集合一致。逐张核对实际
PNG/规格摘要，重新渲染原生 4:5 并比较字节；不接受漏行、重复、旧版本、
任意外部图片路径或无法复现的快照。结果仅为私有配对登记表，包含前后版本
与摘要，人工结论、审核秒数、修正秒数和次数全部留空。按 SKU×版式从
实际实时记录转填，不从版本差推算人工次数/耗时；不执行 OCR 或模型。
输出不覆盖已有文件，stdout 提供输入与登记表 SHA-256；状态始终为
`UNMEASURED_WORKSHEET`，并不替代最终 M6 门禁或人工测量认证。真实 SKU
登记表与审核包均不得上传到 Git。

**匿名汇总已录入的人工观测。** 首轮和最终评审 CSV 应保留实际的人工总体
结论、审核员代号及 UTC 审核时间。填写配对登记表后，用同一 journal 和
两个审核包重新核对，再生成匿名 JSON（不输出 SKU、审核员或证据引用内容）：

```bash
uv run --locked python -m scripts.summarize_m6_effort_pairs \
  --journal data/eval_runs/m6_real_sku_batch_001/batch_import_results.json \
  --first-reviews data/eval_runs/m6_review_package_001/m6_output_reviews.csv \
  --final-reviews data/eval_runs/m6_review_corrected_001/m6_output_reviews.csv \
  --measurements data/eval_runs/m6_effort_001/effort_pairs.csv \
  --output data/eval_runs/m6_effort_001/effort_summary.json
```

每个 SKU×版式的身份列必须匹配原始已验证快照；人工结论须与对应评审表
一致，同一行使用同一审核员，且需实际证据引用。耗时为非负有限秒数
（至多三位小数），次数为非负整数。缺失记录留空，明确无修正才记录 0 秒、
0 次及不变的图片、规格、判断；共享修正的实际主动时间不得重复归入两个
版式，无法归因则留空。首轮覆盖不足 100% 时，完整通过率为 null；修正
耗时总量/中位数及每输出次数中位数仅覆盖已记录的行，不外推缺失行。
状态 `OPERATOR_MEASUREMENTS_ONLY_NOT_ATTESTED` 表示本地一致性与人工自报，
不能认证身份、授权、耗时、OCR 或真实质量，不能替代最终 M6 验收。


### 两名审核员的一致性分析（不合并标签、不自动裁决）

需要双人复核时，从同一份冻结工作表复制两份独立 CSV。两名审核员应在互不查看对方标签的情况下分别完成全部 SKU×版式评审；两份文件必须保留相同的 cohort、SKU、版式、poster/version、源素材/请求/规格摘要、图片路径和图片 SHA-256，仅允许审核员代号、字段标签、整体判断、理由与审核时间不同。审核员代号只用于区分两份输入，不证明真实身份，也不证明评审过程独立。

先按前文流程完成 M6 全量元数据与 OCR 证据校验，得到绑定其中一份审核 CSV 的 `status=PASS` 报告，再运行：

```bash
uv run --locked python -m scripts.compare_m6_reviewers \
  --validation-report data/eval_runs/m6_validation_manual_001/report.json \
  --reviewer-a data/real_trial/reviewer_a.csv \
  --reviewer-b data/real_trial/reviewer_b.csv \
  --output data/eval_runs/m6_validation_manual_001/reviewer_agreement.json
```

工具会拒绝审核员代号相同、SKU×版式集合不一致、图片或版本等不可变字段不一致、无效标签、缺少审核时间、M6 报告未绑定两份输入之一或 M6 样本不足 20 个的情况。输出只包含每个字段和整体判断的混淆计数、全状态原始一致率与名义 Cohen's kappa、仅对双方均给出 PASS/FAIL 的决策一致率，以及 UNVERIFIED 和 N/A 分歧数量；不输出 SKU ID、审核员代号、图片路径或自由文本理由。

对可出现 N/A 的字段，报告额外拆分两层统计：`applicability` 把标签归并为 APPLICABLE/N/A，单独计算两名审核员对字段是否适用的一致率；`applicable_label_agreement` 仅保留双方都未标记 N/A 的样本，再计算 PASS/FAIL/UNVERIFIED 标签一致率。N/A/N/A 计入适用性一致，但不进入适用标签分母；N/A 与其他标签构成适用性分歧，并从适用标签分母排除。这样不会把大量共同 N/A 误读为商品质量标签的一致。若某个分母为零，比例和 kappa 返回 null。若期望一致率为 1（例如两人对所有样本都给出相同的单一标签），kappa 按定义记为 null，不伪造为 1。

**一致性不是准确率或质量通过率。** 工具不会把两人的标签合并为共识，不覆盖原始 CSV，也不自动裁决分歧；有分歧的输出必须另行人工复核并保留原始两份标签与独立裁决记录。审核员身份/独立性、素材授权、OCR 真实执行、产品质量和发布许可仍是各自独立的证据门禁。报告状态固定为 `PAIRWISE_AGREEMENT_ONLY_NOT_ADJUDICATED`，不授权修复、导出或发布。

### 网页逐 SKU OCR 对照检查

当一个已完成的批次已准备 M6 审核包，并且保存了 `m6_paddle_ocr_evidence.json`，可在同一批次点击「查看逐 SKU OCR 核对」。服务器使用已有的 `verify_ocr_capture` 对整个冻结 cohort、评审 CSV 和 OCR 声明执行一致性检查，然后对所选 SKU 的方形/原生 4:5 两张原始 PNG 再做 SHA-256 核验。界面同步展示 CSV 人工标签（标题、价格、价格位置、总体状态）、OCR 文本、置信度和检测框坐标。可以在 SKU 下拉列表中切换；不会向服务发送任意文件路径。

API：`GET /api/batches/{batch_id}/m6-ocr-review?sku_id=<SKU>`。首次请求不带 `sku_id` 时默认选择排序后的第一件商品。为控制响应与前端绘制开销，仅返回当前 SKU 的两个版式，每版式至多 20 行、文本截断到 160 个字符，并返回总行数、剩余行数与缺坐标行数。需要全部识别行时查看原始 JSON；**不要把截断视图用于计算准确率**。数据仅在本地回环 HTTP 页面显示，前端使用 `textContent` 处理 OCR 与 CSV 字符串，避免将不可信识别文本解释为 HTML。对失效批次、缺证据、旧 CSV、图片哈希变化及非法 SKU 请求会拒绝输出。

该视图只是供人工核对的 **read-only review aide**。即使 OCR 文本恰好匹配人工评分、字段标为 PASS，仍不表示独立验证了模型真实性、价格准确性、素材使用许可或 20 SKU 业务验收。人工结果仍在现有 CSV 和最终 M6 门禁管理，不在该页面写入或自动审批。

### 通过网页生成与下载 OCR 标注预览

在已经完成的网页批次中，先使用「准备 M6 离线审核包」生成审核 CSV 与两种版式图片，再在本机安装适用版本的 PaddleOCR/PaddlePaddle 并执行真正的 OCR 采集命令。回到批次页面（也可从「历史网页批次」进入），点击「准备 OCR 标注预览」后，可使用「下载 OCR 标注 ZIP」保存本地审核辅助文件。

此入口不接收用户指定路径、不运行 OCR、不调用付费模型；仅从本机既有的 `m6_review_package` 读取冻结证据。接口 `GET /api/batches/{batch_id}/m6-overlay` 只报告文件是否存在；`POST` 必须显式执行，且已有 ZIP 时绝不覆盖；`GET .../download` 在实际返回文件前重新核对当前的 CSV/OCR/image SHA-256 和 ZIP 内所有预览图的 SHA-256。批次未完成、缺失或篡改证据、图片变化、危险符号链接和失效 ZIP 会阻断操作。

请注意：OCR JSON 中 `real_ocr_inference_attempted` 是本机自述，单独看网页状态或标注 ZIP 不代表独立证明真实推理、源素材许可、价格/商品正确或 M6 验收通过。网页仅支持可信本机回环地址，不具备用户身份验证和公网服务能力。

### 为人工审核生成 OCR 检测框标注图

M6 保存 `m6_paddle_ocr_evidence.json` 以后，可在本地运行：

```bash
uv run --locked python -m scripts.render_m6_ocr_overlays \
  --package-dir data/eval_runs/web_batches/<BATCH_ID>/m6_review_package
```

该命令**不运行模型、不修改原始海报或人工标签**。它读取已冻结的 `m6_output_reviews.csv`、OCR 采集 JSON 和原 PNG，校验完整 SKU×方形/4:5 集合、OCR 声明格式、来源哈希与当前图片字节，然后生成 `m6_ocr_review_overlays.zip`。ZIP 中包含两种画布尺寸的带数字编号检测框 PNG 及 `m6_ocr_overlay_manifest.json`，含对应的原图 SHA-256、标注图 SHA-256、OCR 证据摘要。标注图的数字与 OCR JSON 中每张图 `recognized_lines` 的 **1-based 行号**对应。沿用现有可视化最多显示前 35 个有坐标的框；清单会标记未画出的数量。没有坐标的文本仍需人工定位，不会臆造矩形或声称价格位置正确。

此 ZIP 使用同目录私有临时文件生成并排他发布：已存在同名文件时拒绝覆盖，生成中失败不发布不完整压缩包。**它不是验收 PASS，也没有验证真实模型执行、素材授权或业务文案正确率**；人工审核仍须参考冻结规格、来源商品与两张原图。若修改了审核 CSV、OCR 证据或源图，原 ZIP 会保留，不会被静默重建；需建立新审核批次并重新执行证据采集。

### 将 M6 OCR 采集绑定至最终本地证据门禁

在完成原有 M5g 账本、M6 授权与人工审核 CSV、M5j native manifest 和 readiness 核验之后，可显式开启**严格 OCR 采集一致性模式**。完整 `validate_m6_cohort` 命令保留已有必填参数，并追加：

```bash
uv run --locked python -m scripts.validate_m6_cohort \
  --manifest data/real_trial/real_skus.csv \
  --registry data/real_trial/m6_cohort_registry.csv \
  --journal data/eval_runs/web_batches/<BATCH_ID>/batch_import_results.json \
  --reviews data/eval_runs/web_batches/<BATCH_ID>/m6_review_package/m6_output_reviews.csv \
  --native-manifest data/eval_runs/m6_native_trial_001/native_trial_manifest.csv \
  --readiness data/eval_runs/m6_native_trial_001/native_trial_readiness.json \
  --ocr-evidence data/eval_runs/web_batches/<BATCH_ID>/m6_review_package/m6_paddle_ocr_evidence.json \
  --require-ocr-evidence \
  --output data/eval_runs/m6_validation_ocr_001/report.json
```

指定 `--require-ocr-evidence` 却缺少文件会返回 `BLOCKED`（退出码 2）；OCR 文件超 8 MiB、符号链接、非官方 schema、模拟引擎标记、跨 cohort、旧评审 CSV SHA、缺少或重复的方形/4:5 行、错误 PNG 摘要/海报 ID、无效识别行/置信度或异常模型指纹声明都会阻断。校验**不调用 OCR**、不重新加载模型，也不修改任何输入；报告保留 `expected_output_count` 原始分母，并新增 `ocr_capture_consistency`、`ocr_capture_observation_count`、`input_sha256.ocr_capture`。

不传 `--ocr-evidence` 的旧调用仍只做历史元数据/文件校验，报告显式标记 `ocr_capture_consistency=NOT_ASSESSED`；此种 `PASS` **不能当作 OCR 通过**。指定匹配采集文件时可能标记 `MATCHED_DECLARED_REAL`，但 `real_ocr_inference_attempted` 是操作者可编辑 JSON 中的声明，模型文件哈希也是采集时的本地记录；两者都不是可信硬件签名或独立执行证明。因此不论本地文件是否匹配，`ocr_runtime_attested=false`、`real_ocr_quality_verified=false`，不计算文字正确率、价格坐标准确率或产品投放资格。应另行结合 M5j 原始推理报告、真实 SKU 素材授权和人工视觉审核检查。

**操作顺序：** 完成人工审核 CSV 的修改后，冻结该文件、再执行 OCR 采集。采集文件绑定 `reviews_csv_sha256`；如果后续任何人工标签改变，严格门禁会拒绝旧 OCR 证据，必须保留旧报告并重新采集一份新的完整证据，不得直接修改 JSON 以绕过冻结绑定。

### M6 已绑定图片与模型的真实 OCR 采集（CLI）

先准备上述 M6 本地审核包。安装适合自己 OS/架构的 PaddlePaddle，并安装 `pyproject.toml` 中可选的 `ocr` extra（PaddleOCR 3.3.0）。只有在两个**现有**模型目录已准备且适配当前 PaddleOCR / PaddlePaddle 版本时，才执行：

```bash
uv sync --locked --extra ocr
uv run --locked --extra ocr python -m scripts.capture_m6_paddle_ocr \
  --package-dir data/eval_runs/web_batches/<BATCH_ID>/m6_review_package \
  --det-model-dir /absolute/path/to/real/detection-model \
  --rec-model-dir /absolute/path/to/real/recognition-model \
  --device cpu
```

采集脚本在本机有界读取 `m6_output_reviews.csv` 与当前图片，检查完整 SKU×方形/4:5 行、同一 SKU 的来源哈希一致性，强制 PNG SHA-256 和 1024×1024 / 1080×1350 尺寸匹配，并记录 PaddleOCR 3.x 实际 `predict()` 的 `rec_texts/rec_scores`、OCR/运行时版本、模型目录 SHA-256 指纹、耗时与每个输出的 SHA。在最后一张图片推理结束、发布证据之前，采集器会重新核对原始评审 CSV 的完整字节摘要、整批 PNG 的实际像素文件摘要与尺寸，以及两份模型目录的完整内容指纹；即使已经识别完成的图片在过程中被替换，也会拒绝产生证据。任何失配/推理失败会阻断整个批次，不发布部分 `m6_paddle_ocr_evidence.json`；已有文件不可覆盖。复核与最终写入之间仍可能存在 TOCTOU 窗口，因此正式执行应使用只读模型挂载和冻结审核包，且本机 SHA-256 不构成独立模型运行认证。

**这仍是证据采集，不是评分。** `CAPTURED_REVIEW_REQUIRED` 明确要求人工和规格核对，不代表价格正确、文字位置正确或海报可投放。`m6_paddle_ocr_evidence.json` 现在可通过上述 `--ocr-evidence --require-ocr-evidence` 参数在 `validate_m6_cohort` 中进行一致性核验，但它仍不能单独证明真实模型执行、OCR 正确率或 M5j/M6 质量验收。文件包含识别出的敏感文案，仅在本机 Git 忽略目录保存，不要公开提交。使用显式模型路径并不构成绝对断网保证；严格离线运行须通过系统或容器网络策略阻断出站连接。Mac M1 的 PaddlePaddle 可用性须与官方安装矩阵核对，必要时用 Linux CPU 环境执行；单元测试使用注入的假引擎，并不代表真实模型已运行。

### 从网页下载离线审核包 ZIP

完成网页 M6 审核包准备后，点击「下载审核包 ZIP」即可获取本机生成的 CSV、准备摘要与当前审核表中列出的两种版式 PNG，不必手动查找 `POSTER_BATCH_DIR`。接口 `GET /api/batches/{batch_id}/m6-package/download` 只读，仅对完整且已有审核包的网页批次有效。它先验证原始批次的产物凭据、所需审核行和图片摘要，再生成安全 ZIP：每张 PNG ≤20 MiB，CSV/JSON ≤2 MB，全部文件解压后总计不超过 256 MiB。**额外的未登记文件不会打包**，避免把本机私有文件意外带出；路径穿越、符号链接、文件损坏或超限会阻止下载。

ZIP 是便于本机导出、离线审核与人工交接的文件集合，**不是完整的科学/业务证据门禁**。两份人工 CSV 会按本机已填写的内容复制，允许仍标为 `UNVERIFIED`。请注意网页服务默认只支持本地回环访问；下载并转交 ZIP 前由操作员自行确认真实 SKU 的使用授权和数据脱敏。此接口既不修改现有审核包也不执行真实 OCR、付费模型或自动批准。

### 完成网页批次后，一键准备离线审核包

如果通过本机工作台「本地批量商品导入与进度」创建 M5g 批次，则完成后可直接点击「准备 M6 离线审核包」，无需再手工复制 `batch_import_results.json` 路径运行 CLI。工作台会先复用已有 `/api/batches/{batch_id}/review-scope` 的完整账本和原始创建凭据验证，再调用 `scripts.prepare_m6_review.prepare_package`，**只将离线草稿生成到** `POSTER_BATCH_DIR/<batch_id>/m6_review_package/`。默认 `POSTER_BATCH_DIR` 为 `data/eval_runs/web_batches`，如自定义环境变量，应以配置的根目录为准。

操作必须显式点击；读取 `/api/batches/{batch_id}/m6-package` 只做预检，不创建目录或执行模型。写操作 `POST /api/batches/{batch_id}/m6-package` 仅对状态 `COMPLETED`、账本完整且产物有效的批次生效；若目录已存在（包括未完成的部分输出），会拒绝覆盖。内部共用 CLI 的离线方形/原生 4:5 图片导出及 `UNVERIFIED` 人工表格，**无真实 OCR、无收费模型调用、无自动批准**。导出后请在本机打开新目录填充授权与审核记录，再使用下面的 M6 进度预览和最终证据门禁。生成包不是审查结果，也不证明 20 个真实 SKU 的质量。

### M6 网页人工进度预览（CSV-only）

在本地运行 Poster Agent 工作台（`uv run --locked python -m app.run_local --port 8000`），打开 `http://127.0.0.1:8000` 的「M6 · 本地评测进度预览」。选择 `m6_cohort_registry.csv` 和 `m6_output_reviews.csv`，点击「查看本地评测进度」。

工作台使用 `POST /api/m6/review-progress`，将所选文件交给**本机服务**在内存中解析；每个 CSV 最多 2 MB，registry 最多 100 行，reviews 最多 200 行。只接受官方模板列名及同一 cohort 的 SKU×版式唯一记录，拒绝重复、额外 SKU、跨 cohort 与格式错误。缺少应有的评审行也会继续计入预期分母。输出按 SKU 显示待补授权/独立性声明、人工字段、时间戳及图片路径/摘要的引用缺口。

**这里的“人工表格齐备”只是 CSV 格式与填写情况检查：** 授权声明是未经核实的人工自述；不打开图片文件、不核对实际 SHA-256、尺寸或 Spec、不读取 M5j、**不执行 OCR、不保存 CSV 或触发付费模型**。CSV 的 `N/A` 是否确实适用，必须留给最终 `validate_m6_cohort` 检查。即使预览没有待补项，也不能代替 M6 最终证据门禁和人工视觉质量验收。CSV 含本地运营数据，不要通过公网服务上传；Poster Agent 只支持本机访问。

## 3. 执行步骤

1. 用 M5g 进行 dry-run 预检；核对 CSV、路径及唯一 SKU ID 后显式 `--apply`。先使用本地免费背景，**不调用付费模型**。
2. 校验账本已完成、预期 SKU 集合与实际生成集合完全一致；不完整批次不得评分。
3. 为每个 SKU 保留方形 PNG 与原生 4:5 PNG；两者都记录 `poster_id` 和 `source_version`，原生图另标 `variant_id=feed_4x5_native`，不虚构独立的 native version ID。方图沿用 M3c 标注，原生 4:5 沿用 M5h/M5i 队列与 M5c 原生审核；两者都在 M6 输出评审表记录实际输出 SHA-256 和人工整体接收状态。
4. 在本机安装和诊断 PaddleOCR 后，真实运行 OCR；记录运行命令、系统架构、Python、PaddleOCR/PaddlePaddle 版本、推理耗时及失败信息。OCR 不可用时明确标记未验证。
5. 使用 M5e/M5j 对**同一冻结批次**进行盘点；仅在审核/报告齐备时显式评分，归档 CSV、报告摘要及 SHA-256。
6. 按下表生成匿名化汇总，不上传客户数据或图像。每一失败类型至少保存本地可复现的样本 ID、输入版本和复现步骤。

### 证据文件清单（本地保存）

| 证据 | 最低要求 | 边界 |
| --- | --- | --- |
| 冻结 M5g CSV | 完整 SKU 行、参数、CSV SHA-256 | 含本地路径，留在本机 |
| M6 cohort registry | 每个 SKU 的类别/家族、授权状态、独立性复核、源图 SHA-256；冻结 registry CSV SHA-256 | 只存本机；不得提交真实行；状态为人工自述 |
| M6 输出评审表 | 每 SKU × 方形/原生 4:5 的图片路径、源版本、输出 SHA、字段状态、人工 overall 与理由；冻结 CSV SHA-256 | 两种尺寸各一行；不作为 M5j OCR 输入 |
| M5g `batch_preflight.json` | 预检成功、SKU 数、不同源图哈希数 | 只证明预检，不证明生成完成 |
| M5g `batch_import_results.json` | `completed=true`、预期 SKU 清单/数量、每个 SKU 的 poster ID、请求与源图摘要 | 原始账本视为私有本地数据 |
| 方形 PNG 与规格版本 | SKU→poster ID/version、PNG SHA-256、规格 SHA-256 | 每次改价/改文案后都视为新版本 |
| 原生 4:5 PNG | 实际导出的 1080×1350 PNG、SKU/version、PNG SHA-256 | 导出需独立保存；不继承方图验收结果 |
| 人工审核证据 | M5c 原生审核记录、审核员 CSV、每个字段的结论与理由 | 审核员代号不证明身份；保留 `unsure` 的原始状态 |
| OCR 证据 | 原生 OCR JSON、运行状态、报告/图片哈希、环境与耗时 | 未运行/失败/弃判不得记为 PASS |
| M5e/M5j 盘点与评分 | `native_trial_readiness.json`、`native_trial_manifest.csv`、`native_real_summary.json`、`native_real_cases.csv`、`native_trial_labels.csv` | 只对指定完整批次评分；保留确切分母 |
| 环境记录 | OS/架构、Python/uv、PaddleOCR/PaddlePaddle 版本、运行命令、总耗时 | 版本信息是诊断记录，不是模型来源的密码学证明 |
| 匿名化摘要与摘要清单 | 最终统计、缺陷清单、对外文件 SHA-256 | 只分享经人工审查后的汇总，不分享客户素材、原始账本或原始标签 |

### 批次完成判定

在开始评分前，必须同时满足：

1. M5g 账本的 `schema_version=m5g-1`、`mode=apply`、`completed=true`；
2. `expected_sku_count` 等于 `expected_sku_ids` 去重后的数量，且 `set(expected_sku_ids) = set(rows.keys())`；
3. M5g 清单 SHA-256 与被冻结的 M5g CSV 一致；M6 cohort registry 的 SHA-256 已记录且 SKU 集合完全匹配，所有素材授权状态有效、`distinct_sku_verified=YES`、`duplicate_source_image_reviewed=YES`，且每个 SKU 都有唯一 poster ID 和有效输入摘要；
4. M6 输出评审表中每个 SKU 恰好有方形与原生 4:5 两条记录，输出 SHA 与实际审核 PNG 一致，且两条记录都明确填写人工 `overall_accept`；`overall_reason` 在 FAIL/UNVERIFIED 时非空；
5. M5j 的 `native_trial_readiness.json` 显示指定批次的所有 SKU 均 READY、`can_score=true`，且批次 SKU 数不少于 20；
6. 每个被评分的**当前最新版本**都具有对应的原生人工审核与成功 PaddleOCR 报告。任何修改版本都必须重新审核并重新运行 OCR。

任一条件不满足时停止评分，先修复或重新运行原流程；不得手动编辑账本来伪造 `completed`，也不得从分母中移除缺失 SKU。

### 本地证据门禁脚本

在 M5g 导入完成、两种尺寸的人工评审表已填写、且 M5j 已输出就绪报告后，运行下面的离线校验。它只读取本地文件，不执行 OCR、不调用模型、不上传数据；退出码 `0` 表示元数据与证据文件通过校验，`2` 表示阻塞项。`PASS` 不是视觉质量或生产就绪结论。

```bash
uv run --locked python -m scripts.validate_m6_cohort \
  --manifest data/real_trial/real_skus.csv \
  --registry data/real_trial/m6_cohort_registry.csv \
  --journal data/eval_runs/m6_real_sku_batch_001/batch_import_results.json \
  --reviews data/real_trial/m6_output_reviews.csv \
  --native-manifest data/eval_runs/m6_native_trial_001/native_trial_manifest.csv \
  --readiness data/eval_runs/m6_native_trial_001/native_trial_readiness.json \
  --output data/eval_runs/m6_validation_001/m6_validation_report.json
```

脚本会记录 manifest、journal、registry、review CSV、M5j native manifest 与 readiness 的 SHA-256，检查至少 20 个 SKU、素材授权状态、SKU 集合一致性、每 SKU 两种输出、最新版本、规格/图片哈希与尺寸，并要求原生 4:5 人工评审 PNG 的哈希与 M5j `native_image_sha256` 一致。缺失输出必须保留为 `UNVERIFIED`，仍计入应有输出分母，并阻塞通过。

商品素材有两种文件身份：M5g 账本的 `product_sha256` 对应原始上传文件，M5j native manifest 的同名字段对应渲染使用的规范化 `assets/product.png`。JPEG 转 PNG 或 RGB 转 RGBA 后，字节哈希正常情况下会变化。最终门禁先验证不可变创建凭据，再将 M5j 哈希与已验证的 PNG 素材比较；原始文件仍按原始清单、账本及 registry 单独核对。不得通过修改账本、人工替换 M5j 哈希或关闭完整性检查来绕过失败。


**评审 PNG 文件边界：** M6 校验最多读取每张 20 MiB 的本地 PNG，空文件或超限文件必须 `BLOCKED`；拒绝直接以符号链接指定的图片文件，避免审核路径被悄然重定向。校验先有界读取一次图片字节，然后对同一份字节计算 SHA-256 并由 Pillow 解码，避免哈希与解码期间分别重开路径导致结果不一致。只有 PNG 格式且尺寸与目标版式相符时才做完整像素解码。文件哈希和解码合法仍不等于商品视觉保真或真实 OCR 验收。

M6 最终校验还会对每个 SKU 重新检查 M5g 创建时保存的不可变 v1 凭据，包括原始商品图、可选 Logo、背景、v1 方图和 v1 规格。校验复用 `app.batch_artifact_integrity.verify_batch_artifact`。即使评审表中的当前图片哈希与 M5j 报告一致，只要原始凭据或源素材已改动，最终状态仍为 `BLOCKED`。后续修订版本继续按原有规则核对当前最新版本，不会替代原始创建凭据。此检查验证本地一致性，不证明素材授权、OCR 真实性或人工评分质量。

## 4. 汇总报告模板

### A. 每个输出尺寸的总体结果

| 指标 | 方形 | 原生 4:5 |
| --- | --- | --- |
| 冻结 cohort 中的独立 SKU 数 | 待测 | 待测 |
| 不同原始商品图 SHA-256 数（单列，不代表商品类别独立性） | 待测 | 待测 |
| 商品类别数 / product_family_id 数 / 图片与包装条件分布 | 同一 cohort，待测 | 同一 cohort，待测 |
| 应有输出数 / 实际生成输出数 | 待测 | 待测 |
| 完成全部适用字段人工审核数 / 应审核数 | 待测 | 待测 |
| 人工 overall_accept PASS / FAIL / UNVERIFIED 数 | 待测 | 待测 |
| 人工 overall 通过率（PASS 数 / 应审核输出数） | 待测 | 待测 |
| 人工 overall 与字段派生状态不一致数 | 待测 | 待测 |
| OCR 成功 / 失败 / 未运行 / 弃判数 | 待测 | 待测 |
| OCR 覆盖率（成功执行数 / 应执行 OCR 输出数） | 待测 | 待测 |
| 总耗时、单 SKU 中位耗时 | 待测 | 待测 |
| 收费模型调用次数 / 实际付费成本 | 0 / 0（基线） | 0 / 0（基线） |

### B. OCR 字段级评测

对每个可由 OCR 预测的字段分别填写结果。价格和原价必须把**文字识别与专属坐标检查同时纳入**；任一项 FAIL 即预测 FAIL，只有两项都 PASS 才预测 PASS，其余为 UNVERIFIED/弃判。

| 字段 | 确定人工标签数 | TP | FP | FN | TN | 弃判数 | Precision | Recall | F1 | Coverage |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| title | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |
| subtitle（适用时） | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |
| price（含坐标） | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |
| original_price（含坐标，适用时） | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |
| cta | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |

### C. 只能人工判断的视觉字段

| 字段 | PASS/correct | FAIL/defective | UNVERIFIED/unsure | 主要缺陷类型 |
| --- | --- | --- | --- | --- |
| sku_integrity | 待测 | 待测 | 待测 | 待测 |
| text_legibility | 待测 | 待测 | 待测 | 待测 |
| composition | 待测 | 待测 | 待测 | 待测 |

### D. 人工价区位置诊断

| 字段 | PASS | FAIL | UNVERIFIED | 主要缺陷类型 |
| --- | --- | --- | --- | --- |
| price_position | 待测 | 待测 | 待测 | 待测 |
| original_price_position（适用时） | 待测 | 待测 | 待测 | 待测 |

所有比率必须展示分子与分母；人工 overall 通过率的分母是全部应审核输出，包括缺失输出，不是已审核或 OCR 成功的子集。OCR 字段指标只在确定人工标签上计算，同时报告弃判和覆盖率；视觉字段没有自动预测，不计算 OCR Precision/Recall/F1。合成测试和 Linux 单图 OCR 不可并入真实 SKU 质量分数。基线默认使用本地免费背景，不调用收费模型；如之后比较付费生图，必须单独申请、估算费用并另列结果。

## 5. 停止条件与缺陷优先级

- **立即停止**：发现未授权素材/客户隐私可能被提交、实际收费调用未获授权、批次 ID/哈希无法对应、导入账本不完整却被接受。
- **阻塞 M6 验收**：真实 SKU 少于 20、任一尺寸缺少可追溯版本、人工标注不完整、OCR 执行与未执行混淆、报告分母与冻结批次不一致。
- P0：商品内容被篡改、价格错误、关键文案错误；P1：文字重叠/裁切、构图不可用；P2：非关键视觉风格问题。

本协议只准备评测，不承诺质量阈值已达到。质量门槛应在正式打分前由产品负责人预先确定并记录，不可看完结果再调整。
