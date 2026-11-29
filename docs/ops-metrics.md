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
