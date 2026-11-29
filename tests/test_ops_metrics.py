"""Bounded process-local HTTP metrics; never export customer identifiers."""

from app.ops_metrics import HttpMetrics


def test_counter_and_histogram():
    metrics = HttpMetrics()
    metrics.observe("GET", 200, 0.02)
    metrics.observe("GET", 503, 0.2)
    result = metrics.render()
    assert 'poster_http_requests_total{method="GET",status_class="2xx"} 1' in result
    assert 'poster_http_requests_total{method="GET",status_class="5xx"} 1' in result
    assert 'poster_http_request_duration_seconds_bucket{le="0.05"} 1' in result
    assert 'poster_http_request_duration_seconds_bucket{le="+Inf"} 2' in result
    assert "poster_http_request_duration_seconds_count 2" in result


def test_arbitrary_methods_do_not_create_labels():
    metrics = HttpMetrics()
    for method in ("customer-secret", "arbitrary-method"):
        metrics.observe(method, 400, 0.01)
    result = metrics.render()
    assert "customer-secret" not in result
    assert "arbitrary-method" not in result
    assert 'poster_http_requests_total{method="OTHER",status_class="4xx"} 2' in result


def test_fresh_process_starts_at_zero():
    metrics = HttpMetrics()
    assert "poster_http_request_duration_seconds_count 0" in metrics.render()
    metrics.observe("POST", 201, 1.0)
    assert "poster_http_request_duration_seconds_count 0" in HttpMetrics().render()
