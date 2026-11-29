"""Business generation metrics count attempts rather than HTTP success."""

from app.generation_metrics import GenerationMetrics


def test_attempts_and_latency_are_partitioned_by_mode():
    metrics = GenerationMetrics()
    metrics.observe("local", "completed", 2)
    metrics.observe("ai", "provider_error", 90)
    metrics.observe("ai", "cancelled", 5)
    result = metrics.render()
    assert 'poster_generation_attempts_total{mode="local",outcome="completed"} 1' in result
    assert 'poster_generation_attempts_total{mode="ai",outcome="provider_error"} 1' in result
    assert 'poster_generation_attempts_total{mode="ai",outcome="cancelled"} 1' in result
    assert 'poster_generation_duration_seconds_count{mode="ai"} 2' in result
    assert 'poster_generation_duration_seconds_bucket{mode="ai",le="60"} 1' in result
    assert 'poster_generation_duration_seconds_bucket{mode="ai",le="+Inf"} 2' in result


def test_replays_do_not_inflate_attempts():
    metrics = GenerationMetrics()
    metrics.replay("local")
    result = metrics.render()
    assert 'poster_generation_replays_total{mode="local"} 1' in result
    assert 'poster_generation_duration_seconds_count{mode="local"} 0' in result


def test_unrecognized_dimensions_never_become_labels():
    metrics = GenerationMetrics()
    metrics.observe("private-customer", "private-exception", 1)
    assert "private-" not in metrics.render()
    assert 'poster_generation_attempts_total{mode="other",outcome="other"} 1' in metrics.render()
