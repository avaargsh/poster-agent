# Linux Docker Compose 部署（单用户开发）

本部署沿用 app.run_local 的回环绑定与应用层网络保护。仅支持可信的 Linux 单用户主机（Docker Engine + Compose v2）；不开放公网、不使用反向代理、不取消鉴权边界。host network 允许宿主机上的其他进程访问回环服务，因此不适合共享主机。容器仍以非 root 用户运行应用。SQLite 与素材使用同一个本地命名卷；不要扩展到多个 Worker。

## CPU 快速启动

```bash
docker compose config --quiet
docker compose up -d --build poster
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

`poster` 使用 `network_mode: host`，Compose 文件不给它设置 `ports`。容器命令是 `python -m app.run_local --port 8000`，启动器默认只绑定 `127.0.0.1`。因此 `docker compose ps` 的 PORTS 列为空。宿主机监听地址是 `127.0.0.1:8000`，可用 `ss -ltn | grep 8000` 核对。

上面的 `curl` 成功时打印 `{"ok":true,"version":"0.3.2"}`。同一地址的 `/`、`/docs` 和 `/canvas` 返回 HTTP 200。

打开 http://127.0.0.1:8000，选择本地背景。无需 GPU 或云端 Key。远程服务器仅建议通过 SSH 本地端口转发访问（例如 ssh -L 8000:127.0.0.1:8000 user@server）。

停止并删除容器，保留 `poster-data` 与 `ocr-cache` 命名卷：

```bash
docker compose down
```

不要附加 `-v` 或 `--volumes`。这两个参数会删除卷中的 SQLite 与素材。仅启动 CPU `poster` 时不会创建 `model-cache`；启动模型 Profile 之后，清理同样不要带 `-v`，除非明确要丢弃模型缓存。

两个应用镜像（`default` / `ocr`）均内置 CairoSVG 2.9.1、系统 Cairo 动态库与 Fontconfig，并沿用 Noto CJK 字体，用于批准版 PNG 导出和画布背景修复的确定性栅格化。两个镜像均通过 `uv sync --locked --no-dev --extra raster` 安装 CairoSVG 及其锁定的传递依赖；OCR 镜像同时选择 `--extra ocr`。宿主机默认 `uv sync` 仍不安装栅格化 extra，可用 `uv sync --locked --extra raster` 显式启用（需系统 Cairo 动态库）。系统软件包和基础镜像摘要仍未完全锁定；OCR 容器平台专属 wheel 使用下文独立哈希锁。默认镜像仍不包含 PaddleOCR/PaddlePaddle，不会启动或下载模型权重。容器冒烟测试会实际渲染 DesignDocument 并校验尺寸与栅格化版本。

## NVIDIA GPU 模型服务

安装匹配驱动和 NVIDIA Container Toolkit，运行 nvidia-smi 核对可用设备；先选择一个有足够显存的 GPU，默认配置不代表显存已验证。版本固定为 v0.32.0，可按官方 recipe 显式覆盖镜像及模型；不要混装不兼容的 vLLM / Omni 版本。

```bash
# 仅文生图；首次模型下载/加载可能较慢
POSTER_IMAGE_PROVIDER=vllm_omni GENERATION_GPU=0 docker compose --profile generate up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8091/health
```

工作台的 AI 背景选项将调用本机 Omni，而不是 DashScope。当前业务流程仍是生成背景 + 确定性文字、价格、Logo 与商品合成，不是全画幅 AI 生图。已有幂等、限流、超时和图片大小校验仍生效。不要在服务就绪前提交任务。

```bash
# 可选服务：先确认另外两张 GPU 具备足够显存
POSTER_IMAGE_PROVIDER=vllm_omni GENERATION_GPU=0 EDIT_GPU=1 VISION_GPU=2 \
  docker compose --profile generate --profile edit --profile vision up -d --build
```

端口：
- 8000：Poster Agent
- 8091：Qwen-Image，/v1/images/generations
- 8092：Qwen-Image-Edit-2511，/v1/images/edits
- 8093：Qwen2.5-VL-7B-Instruct，/v1/chat/completions

图像编辑和视觉理解已提供独立模型容器、复用适配器及显式候选图/视觉诊断 CLI。画布已支持与当前批准版本绑定的背景遮罩和持久化编辑候选（#186、#187）；需显式启用 `POSTER_DESIGN_MASKED_REPAIR_ENABLED=1` 并准备 `edit` Profile，由 named export reviewer 提交，详见[画布修复与候选](design-repair-plan-preview.md#persistent-background-repair-candidates)。候选不会自动写入设计或产生新审批。持久化 Visual Critic 复用同一个 SQLite 账本，支持本地 Ollama（profile v1）和 Compose vision vLLM（profile v2）。启用 `vision` Profile 不会自动开启视觉检测；仍需显式设置 `POSTER_DESIGN_VLM_RUNS_ENABLED=1`、匹配服务模型的 `POSTER_DESIGN_VLM_MODEL_CONFIG_JSON` 和命名审核权限，详见[本地 VLM 执行](design-vlm-shadow-runs.md#optional-vllm-provider-profile-v2)。不能把服务健康或接口返回视为商品质量验收。可选 CPU OCR 镜像已通过构建和容器启动冒烟测试；真实 OCR 模型推理、商品精度及生产级权限仍待独立验证。单 GPU 环境请分时运行模型，先停止不需要的服务；服务未启动时对应能力不可用。默认 GPU 0/1/2 为不同设备，并非自动调度。量化、缓存和并行参数需按具体模型、显卡及官方 recipe 验证后配置。

## 运维

```bash
docker compose --profile generate --profile edit --profile vision ps
docker compose logs --tail=100 poster
docker compose logs --tail=100 image-generation
docker compose --profile generate --profile edit --profile vision down
```

若本次只启动了 CPU `poster`，使用上一节的 `docker compose down`。上面的带 Profile 命令用于同时停止已启用的模型服务。两种写法都不附加 `-v` 或 `--volumes`，以免删除数据。备份前停止 poster，备份 poster-data 命名卷（含 SQLite 与图片）；模型缓存 model-cache 可单独清理或重建。HF_TOKEN 和云端 Key 仅通过本机环境提供，不写入仓库。默认模型端口均为回环地址，不设置公开 ports。容器镜像下载、GPU 推理、全流程回归尚需实际运行验证。

官方文档：
- https://docs.vllm.ai/projects/vllm-omni/en/stable/getting_started/installation/gpu/
- https://docs.vllm.ai/projects/vllm-omni/en/stable/serving/image_generation_api/
- https://docs.vllm.ai/projects/vllm-omni/en/stable/serving/image_edit_api/
- https://docs.vllm.ai/projects/recipes/en/stable/Qwen/Qwen-Image.html
- https://docs.vllm.ai/projects/recipes/en/stable/Qwen/Qwen2.5-VL.html

## 预检与模型 Smoke Test

在仓库根目录执行，不需要启动容器或下载模型：

```bash
python3 -m scripts.deployment_preflight
python3 -m scripts.deployment_preflight --profile generate
python3 -m scripts.deployment_preflight --profile generate --profile edit --profile vision
```

预检读取 Docker 服务、解析实际 Compose 环境、查询 GPU index/UUID 和显存，拒绝缺失设备及选中 Profile 的 GPU 冲突（包括 index 与 UUID 指向同一设备）。它不检查其他进程的 GPU 租约，也不证明 NVIDIA Container Toolkit 可用、镜像兼容或模型能装入显存。启动时须使用与预检完全相同的环境变量及 Profile；不要同时运行分时部署的旧模型容器。

启动后（使用同一 Compose 配置）：

```bash
docker compose exec -T poster python -m scripts.model_smoke generate
docker compose exec -T poster python -m scripts.model_smoke generate --infer
docker compose exec -T poster python -m scripts.model_smoke edit vision --infer
```

默认仅访问本地 /health 和 /v1/models，确认模型名称唯一匹配。显式 --infer 才调用文生图、multipart 图像编辑或多模态 Chat Completions；输入均为程序合成样本，不上传客户素材。输出为逐服务 JSON，非零退出表示检查失败；不自动重试、不写入海报库、不声明模型真实性或业务质量。图像结果只接受经过现有字节、像素和格式校验的 Base64 数据，不下载响应中的 URL。Vision 检查响应协议，不评估语义正确性。

离线测试：

```bash
uv run --locked python -m pytest -q tests/test_deployment_preflight.py tests/test_model_smoke.py tests/test_omni_image_provider.py
```

参考对应固定版本协议：https://docs.vllm.ai/projects/vllm-omni/en/v0.32.0/serving/ 。Visual Critic profile v2 已使用独立的 `operator_deployment_digest` 记录操作员声明的 vLLM 部署身份，保留 v1 Ollama 的 digest 契约；模型名称、部署摘要和健康检查均不构成权重或模型执行真实性证明。

## 本地图片编辑候选与视觉诊断

模型适配器在 app/local_model_provider.py，Smoke Test 与下列操作共用。先启动对应 Profile，使用同一环境配置。宿主机已安装锁定依赖时可直接调用；容器模式可先通过 docker compose cp 将经授权的素材复制到独立测试目录，避免与海报库混用。

```bash
# 明确执行推理，候选输出必须为不存在的 PNG 文件
uv run --locked python -m scripts.local_model_candidate edit ./source.png \
  --prompt "Improve background lighting and keep the product unchanged" \
  --output ./candidate.png --apply

# 只输出结构化视觉建议，不修改图片
uv run --locked python -m scripts.local_model_candidate critique ./candidate.png --apply
```

使用 OMNI_EDIT_MODEL / VISION_MODEL 环境变量指定与服务一致的模型。调用前检查模型名称，固定本机 8092/8093，禁用代理、重定向和自动重试。输入限制为 4 MiB、2048 像素边长，重新编码 PNG 后传输，不接收远程图片 URL。视觉输出严格复用 QualityFinding 校验。未使用下文的二值 Mask 时，候选不保证 SKU、Logo、文字或价格保真；即使使用 Mask，也只能保证黑色区域的归一化 RGB 像素保持不变。禁止直接覆盖原海报。CLI 不写入业务数据库，不产生正式 Visual Critic journal 或修复授权，不提供持久幂等执行；仅限操作员显式测试。错误或超时后不要自动重试。真实 GPU 与端到端画布集成尚未验证。

离线验证：

```bash
uv run --locked python -m pytest -q tests/test_local_model_provider.py tests/test_model_smoke.py
```

### 二值 Mask 局部候选

```bash
uv run --locked python -m scripts.local_model_candidate edit ./source.png \
  --prompt "Improve the background lighting" --mask ./editable.png \
  --size 1024x1024 --output ./masked-candidate.png --apply
```

Mask 必须为与归一化 RGB 原图同尺寸的单通道二值 PNG，白色允许修改，黑色保留；拒绝全黑、全白、非二值及尺寸不一致的 Mask。原图必须匹配所选输出尺寸，候选返回尺寸不匹配时拒绝合成，不自动缩放。模型仍收到完整原图；Mask 在模型返回后由确定性像素合成执行，并非模型原生 inpainting 或隐私遮盖。黑色区域与归一化 RGB 原图逐像素一致；白色区域内的商品及文字仍需人工验证。保存新的 PNG 候选文件，不修改业务库。此 CLI 不接入画布修复账本；画布的独立持久化背景候选路径见[画布修复与候选](design-repair-plan-preview.md#persistent-background-repair-candidates)，仍不自动应用候选或授权发布。

隔离测试：`uv run --locked python -m pytest -q tests/test_mask_composite.py`。

## 统一运维命令 posterctl

使用宿主机 Python 3（仅标准库）、本地 Linux Docker Engine 与支持 --wait 的 Compose v2。先由操作员安装 Docker、NVIDIA 驱动及 Container Toolkit；不自动 sudo、不修改系统、不安装驱动。以下命令在仓库根目录执行。

```bash
# CPU-only 安装与启动（不下载模型权重）
python3 -m scripts.posterctl doctor
python3 -m scripts.posterctl install
python3 -m scripts.posterctl start

# 切换至本地图像生成
python3 -m scripts.posterctl stop
GENERATION_GPU=0 python3 -m scripts.posterctl start --profile generate

# 完整三模型部署（需三张可用 GPU）
python3 -m scripts.posterctl stop
GENERATION_GPU=0 EDIT_GPU=1 VISION_GPU=2 python3 -m scripts.posterctl start \
  --profile generate --profile edit --profile vision --wait-timeout 3600

python3 -m scripts.posterctl status
python3 -m scripts.posterctl smoke --profile generate
python3 -m scripts.posterctl smoke --profile generate --infer
python3 -m scripts.posterctl stop
```

doctor 仅预检；install 构建应用并拉取显式选择的模型服务镜像，不启动服务；start 预检后构建并等待所选服务健康，默认等待上限 1800 秒；stop 停止所有项目服务并保留容器和数据卷；status 列出所有项目容器。未选择 generate 时保留 DashScope 路由（本地渲染无需 Key），选择 generate 自动启用 Omni。命令固定本仓库 Compose 文件和项目名，显式 Profile 覆盖继承的 COMPOSE_PROFILES。镜像和 GPU 配置仍来自环境变量/本仓库 .env。

切换 Profile 前显式 stop；拒绝未选中的运行中、重启中、暂停或删除中的 GPU 容器。不提供跨进程 GPU 租约，禁止并行运行运维命令；其他项目、手动 Docker 命令或外部进程仍需操作员协调。start 超时或失败不自动删除服务、重试推理或回滚，请先 status 检查。健康状态只证明本机服务响应，不证明真实模型推理；smoke --infer 单独执行。远程 Docker context、共享服务器和公网部署不受支持。

```bash
uv run --locked python -m pytest -q tests/test_posterctl.py tests/test_deployment_preflight.py
```

Docker 参数参考：https://docs.docker.com/reference/cli/docker/compose/up/ 与 https://docs.docker.com/reference/cli/docker/compose/ps/ 。


### 共享 Mask 修复执行器

`app/masked_repair.py` 提供 `execute_masked_repair`，CLI 与现有 DesignDocument 背景候选服务共用同一执行逻辑。输入原图与二值 Mask 必须在调用模型前通过几何校验，候选输出不得缩放。返回候选 RGB 图、原始输入 SHA-256、Mask SHA-256 和可编辑像素数量。这些字段是本地输入与像素合成记录，不是模型权重证明、持久化操作账本或发布授权。调用方仍负责 revision 绑定、明确授权、持久化及幂等处理；画布背景候选服务已提供这些应用层约束，CLI 不具备持久化账本。

离线测试：`uv run --locked python -m pytest -q tests/test_masked_repair.py tests/test_mask_composite.py tests/test_local_model_provider.py`。

### 离线候选复验

```bash
uv run --locked python -m scripts.local_model_candidate recheck ./source.png \\
  --candidate ./candidate.png --mask ./editable.png
```

不调用模型、不需要 GPU、无需 --apply。对同尺寸归一化 RGB 像素逐像素比较，输出原图、候选及 Mask 的 SHA-256、可编辑像素数和区域内外改变像素数。MASK_PRESERVED（退出码 0）只表示至少一个可编辑像素变化且保护区无变化；NO_PIXEL_CHANGE 与 PROTECTED_PIXELS_CHANGED 返回非零。错误输入也返回非零。此检查不证明修复有效、OCR 正确、商品语义一致、模型运行真实性或发布资格，不更新设计或审批。

离线测试：`uv run --locked python -m pytest -q tests/test_candidate_recheck.py tests/test_masked_repair.py tests/test_mask_composite.py`。


## 可选 PaddleOCR CPU 容器

默认 `POSTER_BUILD_TARGET=default` 不安装 OCR 重依赖。Linux x86_64（容器目标 `linux/amd64`、CPython 3.12）主机可显式选择 `ocr` 镜像。该目标依赖 Docker BuildKit；不支持的目标架构会明确失败，而非回退到未锁定安装。宿主机的 macOS/Linux 原生 OCR 安装路径不受影响。

PaddleOCR 3.3.0 等依赖仍由 `uv.lock` 管理。额外的五个 Python wheel 分别由 [PaddlePaddle CPU 索引锁](../deploy/ocr-vendor-linux-amd64-cp312.txt)（PaddlePaddle、NetworkX、opt-einsum、safetensors）和 [PyPI 锁](../deploy/ocr-pypi-linux-amd64-cp312.txt)（protobuf）管理。构建在一次性 wheelhouse 阶段按独立索引下载二进制 wheel，验证 SHA-256，不解析传递依赖；同步 `--extra ocr --extra raster` 后，在禁网步骤中从 wheelhouse 验证哈希并安装，再检查依赖兼容性和 uv 锁不漂移。哈希或平台不匹配即构建失败；wheelhouse 不进入最终镜像。构建断网导入 CairoSVG、PaddlePaddle、PaddleOCR，不加载模型。更新这五个制品时应重新核实来源、版本、hash、依赖和完整容器测试；哈希锁不等于供应商签名、完整镜像可重复构建或漏洞清除。

```bash
POSTER_BUILD_TARGET=ocr python3 -m scripts.posterctl install
POSTER_BUILD_TARGET=ocr python3 -m scripts.posterctl start
# 诊断，不执行推理
docker compose exec -T poster python -m scripts.ocr_probe
# 显式真实推理：首次可能下载模型
docker compose exec -T poster python -m scripts.generate_demo
docker compose exec -T poster python -m scripts.ocr_probe --infer --image data/examples/sample_preview.png
```

可以同时选择图像生成、编辑或视觉理解 Profile。每次 build/start 使用相同 POSTER_BUILD_TARGET，或在本地 .env 中配置。OCR 运行于 Poster 应用进程内的 CPU，并非独立 RPC 服务；默认镜像仍可无 OCR 启动。PaddleX 缓存 `ocr-cache` 与业务卷分离；缓存目录以应用 UID 10001 初始化，不要删除业务卷。默认及 OCR 两种 CPU 镜像已通过 [实际容器冒烟测试](https://github.com/avaargsh/poster-agent/actions/runs/46317538119)；该记录不证明真实 OCR 模型下载、权重缓存复用、精度或实际负载下 CPU 内存需求。


### 容器验证 CI

新增 [Container smoke](../.github/workflows/container-smoke.yml)，仅显式 Ready for review、添加 `ci:container` 标签或手动运行触发。针对 default/ocr 两种 CPU 镜像分别验证构建、Compose 启动、HTTP 健康、工作台入口、非 root UID 和两个命名卷在容器重建后仍可读写。同时离线检查镜像内选定的锁定依赖仍一致（OCR 镜像核对独立哈希锁的额外包版本及顶层安装清单），并检查安装后的依赖兼容性；OCR 镜像额外验证实际导入的 OpenCV 模块归属、版本、原生扩展和 ELF 动态库解析。默认验证 OCR 包版本及 NOT_RUN 诊断，不运行真实模型。手动 workflow_dispatch 可选 real_ocr，使用合成图片执行真实 OCR 与证据检查。测试使用独立 GitHub-hosted runner 和临时项目卷，清理命令只用于该 CI 环境，用户部署仍不得随意删除数据卷。



## Canvas 联合检测：Compose 中的固定 OCR 模型

DesignDocument OCR 与普通 OCR probe 使用不同的配置契约。启用 Canvas OCR 前，
先选择 `POSTER_BUILD_TARGET=ocr`，在容器可见的独立绝对目录中预置两个可信模型；
例如使用现有 `ocr-cache` 卷下的 `/home/poster/.paddlex/pinned/detector`
和 `/home/poster/.paddlex/pinned/recognizer`。先启动 OCR 镜像（检测默认关闭），
由操作员将已准备好的完整模型文件放入上述目录并确保 UID 10001 可读。
不要把云端密钥或模型权重提交至 Git。

```bash
# 在已经启动的 OCR 容器内生成与运行时一致的目录摘要，不下载、不推理
export POSTER_DESIGN_OCR_MODEL_CONFIG_JSON="$(docker compose exec -T poster python -m scripts.ocr_profile --detector /home/poster/.paddlex/pinned/detector --recognizer /home/poster/.paddlex/pinned/recognizer)"
export POSTER_DESIGN_OCR_RUNS_ENABLED=1
# 另外按 design-vlm-shadow-runs.md 设置 VLM profile 和 named reviewer policy。
POSTER_BUILD_TARGET=ocr python3 -m scripts.posterctl start --profile vision
```

Compose 传递 OCR 开关及 JSON profile；不设置时保持关闭，模型配置缺失时执行
拒绝。脚本复用运行时目录哈希与 profile 校验，不会下载模型、写入配置、启动检测或
自动授予审核权限。生成配置并不证明权重真实性；请先确认模型来源。
现有 ocr-cache 卷可写，并非 OS 级只读模型存储；禁止运行时修改模型，实际部署仍需
操作员提供只读/不可变模型存储及网络隔离。具体约束见
[固定模型文档](design-ocr-offline-model-pins.md)。容器 CI 使用合成文件验证配置传递，
不将该结果视为真实模型推理证据。

## Optional GPU free-memory floor

The existing `posterctl doctor/install/start` preflight checks GPU allocation and validates the NVIDIA inventory. Set a positive integer MiB floor explicitly in the operator's shell for each selected service:

```bash
# Example threshold only; not a recommended model memory requirement.
export POSTER_VISION_MIN_FREE_MIB=16000
VISION_GPU=0 python3 -m scripts.posterctl doctor --profile vision
```

Available variables: `POSTER_GENERATE_MIN_FREE_MIB`, `POSTER_EDIT_MIN_FREE_MIB`, `POSTER_VISION_MIN_FREE_MIB`. Unset variables preserve advisory-only behavior (`NOT_CONFIGURED`). Invalid inventory or a configured floor exceeding currently free memory blocks preflight; meeting the floor reports `MINIMUM_MET`, not model fit. This is a read-only observation, not a reservation. Set thresholds from measured workload requirements and account for weights, KV/activation buffers, resolution, batching, quantization and allocator overhead. Existing running models can consume memory, so a configured floor can also block a restart until they are stopped. Real NVIDIA runtime compatibility and actual model-memory fit remain unverified; no automatic GPU eviction or model loading is performed.

Focused verification: `uv run --locked python -m pytest -q tests/test_gpu_capacity.py tests/test_deployment_preflight.py`.

## 单 GPU 模型分时切换

在可信单用户 Linux GPU 主机上，一张显卡可由操作员按阶段运行生成、编辑或视觉理解服务。先完成全部进行中的任务并关闭新请求，再明确执行：

```bash
# 显存数值仅为演示配置，并非模型最低需求。
python3 -m scripts.model_switch generate --gpu 0 --min-free-mib 16000 \
  --confirm-stopped-work
# 完成生成任务后，显式切换至编辑：
python3 -m scripts.model_switch edit --gpu 0 --min-free-mib 16000 \
  --confirm-stopped-work
# 完成编辑任务后切换至视觉理解：
python3 -m scripts.model_switch vision --gpu 0 --min-free-mib 16000 \
  --confirm-stopped-work
```

工具首先解析 NVIDIA GPU index/UUID，并固定目标 UUID；检查目标总显存、Docker 与 Compose 配置后，复用 posterctl 停止原应用及所有模型服务。每次重新查询显存，直到观察到操作员指定的可用显存阈值，然后复用 posterctl start 及容量预检启动唯一目标 Profile（应用也会重新启动）。`--release-timeout` 默认 120 秒，`--wait-timeout` 默认 1800 秒；真实命令及驱动查询耗时可能额外占用时间。命令保留模型缓存、容器和数据卷，不执行推理、不自动重试、不删除资源。

确认参数仅为操作员声明，不检测在途任务，也不阻止其他客户端发出请求。禁止并发运维、外部 GPU 占用及共享服务器使用。显存达到阈值只证明观察时的可用量，不是 GPU 独占、释放全部上下文或模型可装载的证明。超时、设备消失、预检或启动失败均不会自动启动其他模型、回滚或重试；停止成功后失败可能导致应用暂时不可用，须先检查 posterctl status，再由操作员恢复。切换目标未包含 generate 时，应用仍沿用 posterctl 的 DashScope provider 配置；不要提交 AI 生图请求，除非明确希望调用相应云服务。仅测试控制流程，不代表真实 GPU 分时切换通过。

```bash
uv run --locked python -m pytest -q tests/test_model_switch.py tests/test_gpu_capacity.py tests/test_posterctl.py
```

## 模型缓存磁盘容量检查

生成、编辑及视觉理解服务复用 `poster-agent_model-cache` 命名卷。已建立该卷并构建本地 poster 应用镜像后，执行只读检查：

```bash
python3 -m scripts.model_cache
# 100 GiB 仅为操作员指定的示例余量，不是权重需求估算。
python3 -m scripts.model_cache --min-free-bytes 107374182400
```

检查仅接受标准本地 Docker volume，拒绝缺失、远程及自定义挂载卷。使用已构建的本地应用镜像运行禁用网络的短生命周期容器，只读挂载缓存，读取 statvfs 的文件系统总容量和可用字节数。不拉取镜像、不下载权重、不遍历文件内容、不创建或清理模型缓存。操作员必须使用可信本机 Docker 并串行执行运维命令；不得在检查期间删除或替换卷。首次部署尚未创建缓存卷时，命令明确返回 BLOCKED，不会自动创建。容量阈值由操作员按照实际权重和临时下载空间设定；MINIMUM_MET 不是下载成功、空间预留、模型完整性或 GPU 装载证明。该命令独立于启动预检，不强制默认磁盘阈值。

```bash
uv run --locked python -m pytest -q tests/test_model_cache.py
```
