# CPU monitoring image digest provenance

This follow-on to #294 preserves the existing Prometheus and Grafana tags and
pins the image indexes they resolved to in Docker Hub on 2026-12-07 UTC.

| Default image | Image index SHA-256 | Linux amd64 manifest SHA-256 |
| --- | --- | --- |
| `prom/prometheus:v3.16.0` | `e04987641b57704f408e31f6373ba4138ecf27cb4a165d24aabb6c38fddd0f06` | `89c1a644817e9ad70fa2af76c84898e327c1de7063735f962e8313b1e28672c3` |
| `grafana/grafana:13.2.6` | `b21409d7951ddcfd63a4b49083e4ef2cc35bc1437d071813bf82bfb238b00bca` | `1dd8c8bcad8e1e1993f13b2f2e172276a26d6aa51e725326bb43707339193944` |

Anonymous registry reads by tag and digest matched the index and the selected
platform-manifest bytes. No image layers were pulled, no containers were started,
and no publisher signature, other platform runtime, or vulnerability claim is made.

Only the two CPU monitoring image references change. Bind addresses, access
controls, volumes, and dashboards are unchanged. The inference and GPU
monitoring Compose files are out of scope. A monitoring smoke run remains
separate from this static validation.
