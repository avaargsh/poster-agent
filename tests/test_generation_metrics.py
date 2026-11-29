"""Business generation metrics count attempts rather than HTTP success."""

from fastapi.testclient import TestClient
from PIL import Image

from app import main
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


def test_http_generation_and_replay_are_distinct(monkeypatch, product_bytes):
    metrics = GenerationMetrics()
    monkeypatch.setattr(main, "generation_metrics", metrics)
    image = Image.new("RGB", (16, 16))
    monkeypatch.setattr(main, "local_background", lambda *args: image)
    monkeypatch.setattr(main, "compose", lambda *args: image)
    result = {"poster_id": "synthetic"}
    monkeypatch.setattr(main.storage, "create", lambda *args, **kwargs: result)
    monkeypatch.setattr(main.execution_store, "begin", lambda *args, **kwargs: None)
    monkeypatch.setattr(main.execution_store, "finish", lambda *args: None)
    client = TestClient(main.app)

    def submit():
        return client.post(
            "/api/posters",
            data={"title": "示例商品", "price": "99", "background_mode": "local"},
            files={"product": ("product.png", product_bytes, "image/png")},
            headers={"Idempotency-Key": "synthetic-key"},
        )

    assert submit().status_code == 201
    monkeypatch.setattr(main.execution_store, "begin", lambda *args, **kwargs: result)
    assert submit().status_code == 201
    output = client.get("/metrics").text
    assert 'poster_generation_attempts_total{mode="local",outcome="completed"} 1' in output
    assert 'poster_generation_replays_total{mode="local"} 1' in output
    assert 'poster_generation_duration_seconds_count{mode="local"} 1' in output
