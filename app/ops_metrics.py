"""Minimal Prometheus text exposition for bounded, process-local HTTP metrics."""

from __future__ import annotations

import threading
from collections import Counter

METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


class HttpMetrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: Counter[tuple[str, str]] = Counter()
        self._buckets = [0] * len(BUCKETS)
        self._count = 0
        self._sum = 0.0

    def observe(self, method: str, status: int, elapsed: float) -> None:
        method = method if method in METHODS else "OTHER"
        status_class = f"{status // 100}xx" if 100 <= status < 600 else "other"
        with self._lock:
            self._requests[method, status_class] += 1
            self._count += 1
            self._sum += elapsed
            for index, upper in enumerate(BUCKETS):
                if elapsed <= upper:
                    self._buckets[index] += 1

    def render(self) -> str:
        with self._lock:
            lines = [
                "# HELP poster_http_requests_total Locally admitted HTTP requests.",
                "# TYPE poster_http_requests_total counter",
            ]
            for (method, status), count in sorted(self._requests.items()):
                lines.append(
                    f'poster_http_requests_total{{method="{method}",status_class="{status}"}} {count}'
                )
            lines.extend(
                [
                    "# HELP poster_http_request_duration_seconds Time until response headers.",
                    "# TYPE poster_http_request_duration_seconds histogram",
                ]
            )
            for upper, count in zip(BUCKETS, self._buckets, strict=True):
                lines.append(
                    f'poster_http_request_duration_seconds_bucket{{le="{upper:g}"}} {count}'
                )
            lines.extend(
                [
                    f'poster_http_request_duration_seconds_bucket{{le="+Inf"}} {self._count}',
                    f"poster_http_request_duration_seconds_sum {self._sum:.17g}",
                    f"poster_http_request_duration_seconds_count {self._count}",
                ]
            )
            return "\n".join(lines) + "\n"
