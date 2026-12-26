# Poster Agent 文档导航

以 [项目 README](../README.md) 为**当前功能、启动方式与阶段状态的唯一入口**。这里保留需要查阅的专项文档；早期阶段记录已移入 [archive](archive/README.md)，不应作为最新行为说明。

## 当前工程手册

| 内容 | 文档 | 适用范围 |
| --- | --- | --- |
| 平台与配置入口 | [根 README](../README.md) | 当前运行、限制、模块、下一步 |
| 命令行入口与参数 | [cli-reference.md](cli-reference.md) | `scripts` 与 `app.run_local` 的用途、调用方式、选项和默认值 |
| DesignDocument 已审批栅格 | [design-approved-raster.md](design-approved-raster.md) | 精确审批版本、SVG/PNG 哈希与渲染边界 |
| DesignDocument 本地 OCR 模型固定 | [design-ocr-offline-model-pins.md](design-ocr-offline-model-pins.md) | 预装检测/识别权重、模型指纹，不自动下载 |
| DesignDocument OCR 操作账本 | [design-ocr-operation-journal.md](design-ocr-operation-journal.md) | 显式操作、幂等与 UNKNOWN 恢复 |
| DesignDocument 真实 OCR smoke（#57） | [design-ocr-manual-smoke.md](design-ocr-manual-smoke.md) | 隔离服务、真实执行、证据回放与负向验证 |
| OCR 运行环境清单 | [design-ocr-runtime-manifest.md](design-ocr-runtime-manifest.md) | 环境、模型、字体与渲染器版本的本地测量 |
| OCR Linux 隔离观察 | [design-ocr-os-isolation.md](design-ocr-os-isolation.md) | 进程、网络命名空间与只读模型挂载的本地观察 |
| OCR 来源漂移验证 | [design-ocr-source-drift-probe.md](design-ocr-source-drift-probe.md) | 已审批来源变化的负向验证，不自动重复推理 |
| Visual Critic 只读预览（实验性） | [design-visual-critic-shadow.md](design-visual-critic-shadow.md) | 已审批图像哈希绑定、视觉缺陷结构化提示，绝不授权修复或发布 |
| 本地 VLM Shadow 执行（实验性） | [design-vlm-shadow-runs.md](design-vlm-shadow-runs.md) | 显式 Ollama 推理、模型摘要锁定、SQLite 操作记录与 UNKNOWN 恢复；不自动修复 |
| 修复规划与复验（实验性 API） | [design-repair-plan-preview.md](design-repair-plan-preview.md) | 账本绑定的修复提案、显式应用、新版本检查与缺陷趋势对比；不自动验收 |
| VLM 质量标注对照（只读） | [design-vlm-shadow-calibration.md](design-vlm-shadow-calibration.md) | 冻结 SKU 人工标签对照、逐类 TP/FP/FN/TN、UNKNOWN 不计负例、完整分母 |
| 本地启动、单 Worker 与网络暴露边界 | [local-only-deployment.md](local-only-deployment.md) | 回环 IP 启动、执行账本、LangGraph 检查点及海报目录的 POSIX 独占锁、禁止非本机暴露 |
| 本地安装与运行排障 | [troubleshooting.md](troubleshooting.md) | 现象、原因与处理：Python/uv、锁同步、.env、前端、Compose、端口、模型与 OCR 固定、数据目录、API 快速开始 |
| 文件持久化与崩溃恢复 | [storage-recovery.md](storage-recovery.md) | 原子文件写入、海报目录分阶段发布、版本提交与 UNKNOWN 边界 |
| V3 版本存储与并发 | [sqlite-versioned-edit-performance.md](sqlite-versioned-edit-performance.md) | CPU 对照实验、历史保留、停机备份与磁盘满回归；不构成生产 SLA |
| uv 开发环境与锁依赖 | [uv-workflow.md](uv-workflow.md) | Python 3.12 / pyproject.toml / uv.lock、开发组、按需 OCR |
| 付费生图与执行恢复 | [paid-call-idempotency.md](paid-call-idempotency.md) | 幂等键、取消与结果未知、并发/每小时限额、受保护的启动恢复 |
| 上游源码复用与适配边界 | [upstream-integration.md](upstream-integration.md) | EcomGen 图片响应解码、MIT 源码声明、候选模块与尚未完成的真实验证 |
| 公开仓库与开源发布准备（M5k） | [open-source-release.md](open-source-release.md) | Apache-2.0 已选定；源码/素材授权与历史审查仍待完成 |
| GitHub Actions 节省额度 | [ci-budget.md](ci-budget.md) | PR Ready 一次 quick；full 与真实 OCR 手动触发 |
| 人工标注和标签导出 | [m3c-human-review.md](m3c-human-review.md) | PNG 逐版审核、人工标注、导出 CSV |
| 审核草稿自动保存与恢复 | [review-progress.md](review-progress.md) | 方形及两种原生 4:5 的部分进度、本机持久化、多页面冲突与断网备份 |
| Mac / Linux 单图 OCR 诊断 | [m3d-ocr-runtime.md](m3d-ocr-runtime.md) | 本地 OCR 环境、诊断与结果证据 |
| 价格区域校验 | [m3e-ocr-price-position.md](m3e-ocr-price-position.md) | 1024×1024 固定模板的启发式区域验证 |
| OCR 识别框叠加 | [m3f-ocr-visual-diagnostics.md](m3f-ocr-visual-diagnostics.md) | 图像证据可视化与导出 |
| GitHub 真正 OCR 推理 | [m3g-real-ocr-actions.md](m3g-real-ocr-actions.md) | Linux CPU 手动模型验证及实验产物 |
| 多渠道安全派生 | [m4a-channel-exports.md](m4a-channel-exports.md) | 4:5、9:16、16:9 PNG，无裁内容；非响应式重新排版 |
| 4:5 原生排版 | [m4b-native-feed.md](m4b-native-feed.md) | 1080×1350 分别布局 SKU/文案/价格/CTA；无收费模型调用 |
| 4:5 原生图独立验收 | [m4c-native-acceptance.md](m4c-native-acceptance.md) | 专用 OCR/价格坐标、源资产与导出哈希绑定，不自动放行 |
| 商品图与 Logo 上传保护 | [m5a-upload-safety.md](m5a-upload-safety.md) | 解码前像素/尺寸限制、EXIF 旋正、元数据清理 |
| 商品图 ICC → sRGB 处理 | [m5b-color-management.md](m5b-color-management.md) | Pillow ImageCms 色彩转换、Alpha 保留、无效 ICC 拒绝 |
| 4:5 原生人工质量标注 | [m5c-native-human-review.md](m5c-native-human-review.md) | SKU、可读性、构图、文案的版本级独立审核/CSV |
| 4:5 原生 OCR × 人工评测 | [m5d-native-evaluation.md](m5d-native-evaluation.md) | 独立报告/图片哈希核验、空间价格规则与弃判指标 |
| 一键盘点原生 4:5 试验 | [m5e-native-trial.md](m5e-native-trial.md) | 审核 / OCR 缺口清单、不同 SKU 计数、显式评分与标签快照 |
| OCR 环境证据与旧结果归档 | [m5f-evidence-run-safety.md](m5f-evidence-run-safety.md) | OCR 包版本/架构记录（非防伪）；评分产物归档与最新运行状态 |
| 真实商品 CSV 安全导入 | [m5g-local-batch-import.md](m5g-local-batch-import.md) | 默认预检、显式 --apply、本地免费背景、执行账本与中断恢复 |
| 本地原生 4:5 审核队列 | [m5h-local-review-queue.md](m5h-local-review-queue.md) | 最新版状态/标题、打开已有预览与人工审核；不运行 OCR |
| 按 M5g 导入批次筛选审核队列 | [m5i-batch-review-scope.md](m5i-batch-review-scope.md) | 浏览器本地读取导入账本，SKU 级筛选已存在的审核队列 |
| M5g 批次独立评测 | [m5j-batch-evaluation.md](m5j-batch-evaluation.md) | 指定导入账本，逐 SKU 最新版本评分，禁止外部海报污染分母 |
| M6 真实 SKU 评测协议 | [m6-real-sku-review-rubric.md](m6-real-sku-review-rubric.md) | cohort 模板、授权治理、逐输出人工验收与本地证据门禁 |

## 证据边界

- **模拟测试**：pytest、手工编写的 OCR 文本样本及程序渲染的 PNG。不能宣称为真实客户准确率。
- **历史真实模型执行（旧版海报链路）**：Linux CPU PaddleOCR 3.3.0 已完成单张程序海报 7 行/7 框推理（[Actions run](https://github.com/musuntana/poster-agent/actions/runs/39586650764)）。根 README 另记录本机 macOS arm64 对 20 个 SKU、40 张导出图的 293 行识别结果；这是操作员侧记录，不是独立运行证明或已完成的质量验收。
- **DesignDocument 新链路**：上述旧版结果不能用于关闭 [#57](https://github.com/avaargsh/poster-agent/issues/57) 或 [#14](https://github.com/avaargsh/poster-agent/issues/14)。按 [手动 smoke 指南](design-ocr-manual-smoke.md) 准备隔离服务、环境清单与固定模型，执行一次显式 OCR，保留精确版本的账本、证据包及独立渠道保存的预期摘要，完成来源漂移与过期版本负向验证。UNKNOWN 不得盲目重试。真实执行、OS 隔离观察及独立人工校准仍待完成；20 个授权 SKU 的人工评测属于 #14，不由合成 smoke 代替。
- **人工数据**：已实现界面与 CSV 评分器，但没有独立审计的真实业务标注集。不要把合成集分数冒充产品准确率。
- **安全**：仍为单机、无鉴权版本；不得部署公开互联网。真实 Qwen API 需要自己的 Key，并可能产生费用。

## 维护约定

新文档优先更新当前指南而不是继续增加 M3h/M3i 的碎片化阶段文件；若内容仅记录一次实验或里程碑，请放入 `docs/archive/`，并在当前索引中说明证据时效。保留 API、测试、复现实验的关键记录，但移除已经被后续版本覆盖的实施建议。

## 本地项目治理

[2026-11-12 CI 修复与历史分支清理](governance/project-governance-2026-11-12.md)。

[2026-10-28 分支整合、修复与验证记录](project-governance-2026-10-28.md)。
