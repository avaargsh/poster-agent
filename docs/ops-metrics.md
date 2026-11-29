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
