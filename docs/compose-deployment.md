# Linux Docker Compose 部署（单用户开发）

本部署沿用 app.run_local 的回环绑定与应用层网络保护。仅支持可信的 Linux 单用户主机（Docker Engine + Compose v2）；不开放公网、不使用反向代理、不取消鉴权边界。host network 允许宿主机上的其他进程访问回环服务，因此不适合共享主机。容器仍以非 root 用户运行应用。SQLite 与素材使用同一个本地命名卷；不要扩展到多个 Worker。

## CPU 快速启动

```bash
docker compose config --quiet
docker compose up -d --build poster
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

打开 http://127.0.0.1:8000，选择本地背景。无需 GPU 或云端 Key。远程服务器仅建议通过 SSH 本地端口转发访问（例如 ssh -L 8000:127.0.0.1:8000 user@server）。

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

图像编辑和视觉理解目前只提供独立模型容器，尚未连接画布修复及 Visual Critic。不能把服务健康或接口返回视为商品质量验收。OCR 容器运行时与生产级权限仍待开发。单 GPU 环境请分时运行模型，先停止不需要的服务；服务未启动时对应能力不可用。默认 GPU 0/1/2 为不同设备，并非自动调度。量化、缓存和并行参数需按具体模型、显卡及官方 recipe 验证后配置。

## 运维

```bash
docker compose --profile generate --profile edit --profile vision ps
docker compose logs --tail=100 poster
docker compose logs --tail=100 image-generation
docker compose --profile generate --profile edit --profile vision down
```

不要使用 down -v 删除数据。备份前停止 poster，备份 poster-data 命名卷（含 SQLite 与图片）；模型缓存 model-cache 可单独清理或重建。HF_TOKEN 和云端 Key 仅通过本机环境提供，不写入仓库。默认模型端口均为回环地址，不设置公开 ports。容器镜像下载、GPU 推理、全流程回归尚需实际运行验证。

官方文档：
- https://docs.vllm.ai/projects/vllm-omni/en/stable/getting_started/installation/gpu/
- https://docs.vllm.ai/projects/vllm-omni/en/stable/serving/image_generation_api/
- https://docs.vllm.ai/projects/vllm-omni/en/stable/serving/image_edit_api/
- https://docs.vllm.ai/projects/recipes/en/stable/Qwen/Qwen-Image.html
- https://docs.vllm.ai/projects/recipes/en/stable/Qwen/Qwen2.5-VL.html
