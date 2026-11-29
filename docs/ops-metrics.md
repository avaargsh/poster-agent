# 应用运行指标

Poster Agent 提供本机 Prometheus 文本接口：

```bash
curl --fail http://127.0.0.1:8000/metrics
```

接口复用已有 loopback peer、Host、Origin 安全边界，不支持远程抓取或反向代理。未增加依赖、不改变启动方式。

| 指标 | 类型 | 含义 |
|---|---|---|
| poster_http_requests_total | Counter | 通过本地网络边界的 HTTP 请求数，按固定 method 和 status_class 聚合 |
| poster_http_request_duration_seconds | Histogram | 请求到响应头就绪的时间，单位秒 |

不记录 URL、查询参数、用户、文档、任务、正文、图片或模型标识。未知 HTTP 方法统一记为 OTHER。拒绝的外部请求和 /metrics 自身不计入。未处理异常归为 5xx；时延不包含完整流式响应体发送。进程内累计，重启归零，当前仅支持单应用进程；不代表 GPU、模型推理、生成成功率或业务质量。

本机 Prometheus 示例配置：

```yaml
scrape_configs:
  - job_name: poster-agent
    static_configs:
      - targets: ['127.0.0.1:8000']
```

在本机或 Linux host-network 的可信监控进程运行。不要通过公开端口暴露应用。Prometheus/Grafana 容器及模型指标独立后续接入。

测试：`uv run --locked python -m pytest -q tests/test_ops_metrics.py`。


## 可选独立监控项目

```bash
python3 -m scripts.posterctl start
docker compose -f compose.monitoring.yaml up -d
# http://127.0.0.1:9090
docker compose -f compose.monitoring.yaml stop
```

固定 Prometheus v3.16.0（官方发布：https://github.com/prometheus/prometheus/releases/tag/v3.16.0），配置只读挂载；独立 TSDB 卷、7 天及 2 GB 保留策略（不是磁盘硬配额）。仅绑定 Linux 回环地址，不开启管理或生命周期 API。与应用项目分离，监控启停不改变业务容器、模型服务或备份逻辑。监控数据不属于业务数据卷。需要本机可信环境；不支持外部访问或公网暴露。

PromQL 示例：`sum(rate(poster_http_requests_total[5m]))`；`histogram_quantile(0.95,sum by(le)(rate(poster_http_request_duration_seconds_bucket[5m])))`。集成工作流验证实际镜像启动、promtool 配置检查、应用 scrape、Counter/Histogram 查询及监听地址；尚待执行确认。未接入 Grafana、模型服务或 GPU 指标。


## Grafana 可选运维面板

Grafana 13.2.6 采用官方 Docker 镜像，固定版本，使用文件 provisioning 自动配置 Prometheus 数据源及 Poster Agent HTTP 面板。仅监听本机 3000，禁用匿名访问和注册。启动前输入强管理员密码（不要提交到 Git）：

```bash
read -rs -p 'Grafana admin password: ' GRAFANA_ADMIN_PASSWORD
echo
export GRAFANA_ADMIN_PASSWORD
docker compose -f compose.monitoring.yaml -f compose.grafana.yaml up -d
```

本机打开 http://127.0.0.1:3000，以 admin 和设置的密码登录。预置面板包含抓取状态、请求速率、5xx 速率、响应头 P95。速率和分位数需要至少两次有效采样；空数据不表示零故障。Grafana 自身数据使用独立命名卷，管理员初始化密码只在首次初始化时生效；已有卷需使用 Grafana 官方密码重置流程。环境变量可被本机 Docker 管理员查看，不适用于不可信或公网环境。停机时使用相同两个 Compose 文件执行 stop，不删除卷；Prometheus 可单独启动，无需 Grafana 密码。

新增 CI 验证实际镜像启动、预置面板、经 Grafana 数据源代理查询 Prometheus 以及回环监听。待执行确认，不宣称浏览器渲染或 GPU 指标已验证。官方文档：https://grafana.com/docs/grafana/latest/administration/provisioning/


## 模型服务采集

Prometheus 固定采集本机三个 /metrics 端点：image-generation 8091、image-edit 8092、vision 8093。每个目标最多接受 10000 个样本，每个样本最多 32 个标签，只保留 vllm: 与 vllm_omni: 命名空间中的指标。未启动的可选模型服务显示 up=0，这是预期情况；up=1 只表示指标抓取成功，不证明模型实际完成推理。Dashboard 预置三项采集状态、vision 运行/等待请求与 token 速率、Omni 端到端 P95；具体指标取决于模型、版本及启动参数，不存在的指标应显示无数据而不是零。vLLM-Omni 官方文档指出统计数据填充需要 --log-stats；当前尚未验证固定镜像及实际模型的参数兼容性，本次不修改模型启动参数。参考：https://docs.vllm.ai/projects/vllm-omni/en/latest/usage/metrics/ 和 https://docs.vllm.ai/en/latest/usage/metrics/ 。

CPU CI 使用明确的合成指标 HTTP 服务验证抓取、job 隔离、过滤及停止后的 down 状态，并检查 Grafana 模型面板已配置；不运行模型、不下载权重、不证明推理吞吐或时延。实际 GPU 服务采集与指标填充需后续验证。


## 可选 GPU 硬件监控

官方 DCGM Exporter 4.6.1-4.8.4-distroless 固定候选镜像。需先确认 GPU/驱动/DCGM 兼容性及 NVIDIA Container Toolkit；本项目尚未实测该镜像的 GPU 启动。仅在可信 Linux 单用户 GPU 主机上显式启用：

```bash
nvidia-smi
docker compose -f compose.monitoring.yaml -f compose.gpu-monitoring.yaml up -d
curl --fail http://127.0.0.1:9400/metrics
```

如需 Grafana，沿用上文密码设置，并在同一 Compose 命令增加 `-f compose.grafana.yaml`。Exporter 只发布本机 9400 端口，使用 GPU 全设备可见性采集基础利用率、显存、温度和功耗，不启用 profiling，不挂载 Docker socket，不使用 privileged 或额外 SYS_ADMIN。若驱动或权限不兼容，先检查官方文档，不默认提升权限。Grafana GPU 面板有六项指标展示（包含抓取状态）；缺失指标不等于零，异常哨兵值被面板过滤。停用时使用相同 overlay 停止 dcgm-exporter；CPU 监控不依赖该容器，未启用时 up=0 属预期状态。

官方参考：https://docs.nvidia.com/datacenter/dcgm/latest/installation/install-dcgm-exporter.html 。CPU CI 只验证 Compose 配置、合成 DCGM 采集、过滤、下线状态和 Grafana provisioning，不证明真实 GPU、驱动兼容性、实际采集或模型推理。真实 GPU 验证须单独执行。


## 海报业务生成指标

`POST /api/posters` 在输入校验、幂等声明成功后才计入实际生成尝试，从本地背景或 AI 背景调用开始计时，到合成、存储及执行账本完成（或异常退出）为止。固定标签 mode=local/ai/other、outcome=completed/provider_error/internal_error/cancelled/other。回放已完成幂等结果单独计数，不重复计入生成；校验拒绝、并发冲突、限额拒绝不进入尝试指标。

- `poster_generation_attempts_total`：结束的生成尝试，按模式与本地结果分类。
- `poster_generation_replays_total`：重复使用已有幂等结果的次数。
- `poster_generation_duration_seconds`：生成尝试墙钟耗时分布（包含失败及取消，不含前置校验）。

本地 completed 不等于 OCR/品牌审核通过或运营采纳；provider_error/cancelled 也不能证明外部模型未执行、未计费或已退款。进程崩溃前未完成的尝试可能无法计数，重启归零；不能替代持久化执行账本。仅覆盖 M1 海报创建路由，不含 Canvas、批任务或其他入口。

PromQL：完成比例 `sum(rate(poster_generation_attempts_total{outcome="completed"}[5m])) / sum(rate(poster_generation_attempts_total[5m]))`；P95 `histogram_quantile(0.95,sum by(mode,le)(rate(poster_generation_duration_seconds_bucket[5m])))`。没有流量时比例无定义。新增测试使用本地合成替身，不调用付费模型。


### Generation Dashboard

Grafana 自动配置 `poster-generation` 面板，分别显示生成尝试速率、本地完成比例、未完成结果分类、P95 耗时、幂等重放速率和平均耗时。按 local/ai 模式区分。无流量时完成比例与平均耗时无定义，不填充为成功或零延迟。

扩展 Monitoring smoke 工作流，通过真实 CPU 应用使用合成 SKU 和本地背景完成一次海报生成，随后以同一幂等键重放；检查 PNG、执行结果、Prometheus 采集值与 Dashboard provisioning。该测试不调用 AI 模型，不代表 OCR、品牌或业务审核通过。真实集成结果以工作流为准。
