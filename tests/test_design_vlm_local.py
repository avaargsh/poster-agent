"""Local Ollama adapter protocol contracts (no network or model downloads)."""

import base64
import json

import httpx
import pytest

import app.designs.vlm_local as local

DIGEST = "sha256:" + "d" * 64
_ORIGINAL_HTTPX_CLIENT = httpx.Client


def _profile():
    return local.load_vlm_profile(
        json.dumps({"schema_version": 1, "model": "llava:latest", "digest": DIGEST})
    )


def _install_httpx_transport(monkeypatch, handler):
    # A test can replace the transport more than once; retain the genuine
    # client class instead of wrapping the previous monkeypatch recursively.
    real_client = _ORIGINAL_HTTPX_CLIENT

    def local_client(**kwargs):
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(local.httpx, "Client", local_client)


def test_fixed_loopback_tags_and_bounded_ollama_chat(monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        assert request.url.host == "127.0.0.1"
        assert request.url.port == 11434
        if request.url.path == "/api/tags":
            assert request.method == "GET"
            return httpx.Response(
                200, json={"models": [{"name": "llava:latest", "digest": DIGEST}]}
            )
        assert request.url.path == "/api/chat"
        assert request.method == "POST"
        body = json.loads(request.content)
        assert body["model"] == "llava:latest"
        assert body["stream"] is False
        assert body["format"] == "json"
        assert body["options"]["num_predict"] <= 512
        assert base64.b64decode(body["messages"][1]["images"][0]) == b"synthetic-png"
        return httpx.Response(
            200,
            json={
                "model": "llava:latest",
                "done": True,
                "message": {"role": "assistant", "content": '{"findings":[]}'},
            },
        )

    _install_httpx_transport(monkeypatch, handler)
    local.verify_ollama_model(_profile())
    assert local.inspect_approved_png(b"synthetic-png", _profile()).findings == []
    assert len(requests) == 2


@pytest.mark.parametrize(
    "listing",
    [
        {"models": [{"name": "llava:latest", "digest": "sha256:" + "a" * 64}]},
        {"models": []},
        {"models": {"name": "llava:latest", "digest": DIGEST}},
        {"models": [{}] * 129},
    ],
)
def test_model_identity_must_match_exact_digest(monkeypatch, listing):
    _install_httpx_transport(monkeypatch, lambda request: httpx.Response(200, json=listing))
    with pytest.raises(local.VLMProviderUnavailable):
        local.verify_ollama_model(_profile())


def test_redirects_oversize_and_claimed_model_mismatch_fail_closed(monkeypatch):
    _install_httpx_transport(
        monkeypatch,
        lambda request: httpx.Response(302, headers={"location": "https://example.org"}),
    )
    with pytest.raises(local.VLMProviderUnavailable):
        local.verify_ollama_model(_profile())

    _install_httpx_transport(monkeypatch, lambda request: httpx.Response(200, content=b"x" * 66000))
    with pytest.raises(local.VLMProviderUnavailable):
        local.verify_ollama_model(_profile())

    _install_httpx_transport(
        monkeypatch,
        lambda request: httpx.Response(
            200, json={"model": "unapproved", "message": {"content": '{"findings":[]}'}}
        ),
    )
    with pytest.raises(local.VLMProviderUnavailable):
        local.inspect_approved_png(b"small", _profile())

    with pytest.raises(local.VLMProviderUnavailable):
        local.inspect_approved_png(b"x" * (4 * 1024 * 1024 + 1), _profile())


def test_chat_returns_bounded_execution_metrics(monkeypatch):
    payload = {
        "model": "llava:latest",
        "done": True,
        "message": {"role": "assistant", "content": '{"findings":[]}'},
        "total_duration": 1_000_000,
        "load_duration": 200_000,
        "prompt_eval_count": 120,
        "prompt_eval_duration": 300_000,
        "eval_count": 18,
        "eval_duration": 400_000,
    }
    _install_httpx_transport(monkeypatch, lambda request: httpx.Response(200, json=payload))

    result = local.inspect_approved_png(b"synthetic-png", _profile())

    assert result.findings == []
    metrics = result.metrics.model_dump(mode="json")
    assert type(metrics["client_elapsed_ms"]) is int
    assert 0 <= metrics["client_elapsed_ms"] <= 60_000
    assert metrics == {
        "client_elapsed_ms": metrics["client_elapsed_ms"],
        "provider_total_duration_ns": 1_000_000,
        "provider_load_duration_ns": 200_000,
        "provider_prompt_eval_count": 120,
        "provider_prompt_eval_duration_ns": 300_000,
        "provider_eval_count": 18,
        "provider_eval_duration_ns": 400_000,
        "output_token_limit": 512,
    }


def test_chat_missing_provider_metrics_remain_null_not_zero(monkeypatch):
    payload = {
        "model": "llava:latest",
        "done": True,
        "message": {"role": "assistant", "content": '{"findings":[]}'},
    }
    _install_httpx_transport(monkeypatch, lambda request: httpx.Response(200, json=payload))

    result = local.inspect_approved_png(b"synthetic-png", _profile())

    assert result.findings == []
    metrics = result.metrics.model_dump(mode="json")
    assert type(metrics["client_elapsed_ms"]) is int
    assert all(
        metrics[field] is None
        for field in (
            "provider_total_duration_ns",
            "provider_load_duration_ns",
            "provider_prompt_eval_count",
            "provider_prompt_eval_duration_ns",
            "provider_eval_count",
            "provider_eval_duration_ns",
        )
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("total_duration", -1),
        ("prompt_eval_count", True),
        ("eval_count", 1.5),
        ("eval_duration", 86_400_000_000_001),
    ],
)
def test_chat_rejects_malformed_provider_execution_metrics(monkeypatch, field, value):
    payload = {
        "model": "llava:latest",
        "done": True,
        "message": {"role": "assistant", "content": '{"findings":[]}'},
        "total_duration": 1_000_000,
        "load_duration": 200_000,
        "prompt_eval_count": 120,
        "prompt_eval_duration": 300_000,
        "eval_count": 18,
        "eval_duration": 400_000,
    }
    payload[field] = value
    _install_httpx_transport(monkeypatch, lambda request: httpx.Response(200, json=payload))

    with pytest.raises(local.VLMProviderUnavailable):
        local.inspect_approved_png(b"synthetic-png", _profile())


def test_duplicate_json_keys_and_untrusted_claims_do_not_parse():
    for content in (
        '{"findings":[],"findings":[]}',
        '{"findings":[{"finding_id":"ok","category":"contrast","severity":"major",'
        '"confidence":0.6,"explanation":"bad","suggested_action":"REVIEW_STYLE",'
        '"repair_authorized":true}]}',
        '{"findings":[{"finding_id":"a","category":"contrast","severity":"major",'
        '"confidence":0.6,"explanation":"bad","suggested_action":"REVIEW_STYLE"},'
        '{"finding_id":"a","category":"spacing","severity":"major",'
        '"confidence":0.6,"explanation":"bad","suggested_action":"REVIEW_LAYOUT"}]}',
        '{"findings":[],"quality_verified":true}',
        '{"findings":[],"release_ready":true}',
    ):
        with pytest.raises(ValueError):
            local.parse_findings(content)


@pytest.mark.parametrize(
    "field,value",
    [
        ("x", False),
        ("y", False),
        ("width", True),
        ("height", True),
        ("x", "0.1"),
        ("width", "0.2"),
    ],
)
def test_vlm_findings_reject_non_numeric_geometry_coercion(field, value):
    finding = {
        "finding_id": "geometry-1",
        "category": "contrast",
        "severity": "minor",
        "confidence": 0.7,
        "explanation": "Synthetic geometry",
        "suggested_action": "REVIEW_STYLE",
        "region": {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.2},
    }
    finding["region"][field] = value
    with pytest.raises(ValueError):
        local.parse_findings(json.dumps({"findings": [finding]}))


@pytest.mark.parametrize(
    "digests",
    [
        [DIGEST, DIGEST],
        [DIGEST, "sha256:" + "a" * 64],
        ["sha256:" + "a" * 64, DIGEST],
    ],
)
def test_duplicate_pinned_model_tags_are_ambiguous_and_rejected(monkeypatch, digests):
    """A valid-looking tag cannot authorize another entry for the same model."""
    listing = {"models": [{"name": "llava:latest", "digest": digest} for digest in digests]}
    _install_httpx_transport(monkeypatch, lambda request: httpx.Response(200, json=listing))
    with pytest.raises(local.VLMProviderUnavailable):
        local.verify_ollama_model(_profile())


def test_unrelated_ollama_tags_do_not_block_one_pinned_model(monkeypatch):
    listing = {
        "models": [
            {"name": "other:latest", "digest": "sha256:" + "a" * 64},
            {"name": "llava:latest", "digest": DIGEST},
        ]
    }
    _install_httpx_transport(monkeypatch, lambda request: httpx.Response(200, json=listing))
    local.verify_ollama_model(_profile())


@pytest.mark.parametrize("done_value", ["absent", None, False, 0, 1, "true"])
def test_chat_findings_reject_missing_or_unfinished_completion(monkeypatch, done_value):
    """Syntactically valid findings cannot be scored from an incomplete response."""
    payload = {
        "model": "llava:latest",
        "message": {"role": "assistant", "content": '{"findings":[]}'},
    }
    if done_value != "absent":
        payload["done"] = done_value
    _install_httpx_transport(monkeypatch, lambda request: httpx.Response(200, json=payload))
    with pytest.raises(local.VLMProviderUnavailable):
        local.inspect_approved_png(b"synthetic-png", _profile())


@pytest.mark.parametrize("role_value", ["absent", None, "user", "tool"])
def test_chat_findings_require_assistant_role(monkeypatch, role_value):
    payload = {
        "model": "llava:latest",
        "done": True,
        "message": {"content": '{"findings":[]}'},
    }
    if role_value != "absent":
        payload["message"]["role"] = role_value
    _install_httpx_transport(monkeypatch, lambda request: httpx.Response(200, json=payload))
    with pytest.raises(local.VLMProviderUnavailable):
        local.inspect_approved_png(b"synthetic-png", _profile())


def test_vllm_profile_keeps_provider_identity_and_checks_complete_response(monkeypatch):
    profile = local.load_vlm_profile(
        json.dumps(
            {
                "schema_version": 2,
                "provider": "vllm",
                "model": "Qwen/Qwen2.5-VL-7B-Instruct",
                "deployment_digest": DIGEST,
            }
        )
    )
    assert profile.provider == "vllm"
    assert profile.fingerprint != _profile().fingerprint
    requests = []

    def handler(request):
        requests.append(request)
        assert request.url.host == "127.0.0.1"
        assert request.url.port == 8093
        if request.url.path == "/health":
            return httpx.Response(200)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": profile.model}]})
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == profile.model
        assert body["stream"] is False
        assert body["max_tokens"] == 512
        data_url = body["messages"][1]["content"][1]["image_url"]["url"]
        assert base64.b64decode(data_url.split(",", 1)[1]) == b"synthetic-png"
        return httpx.Response(
            200,
            json={
                "model": profile.model,
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"findings":[]}'},
                    }
                ],
            },
        )

    _install_httpx_transport(monkeypatch, handler)
    local.verify_vllm_model(profile)
    result = local.inspect_approved_png(b"synthetic-png", profile)
    assert result.findings == []
    assert len(requests) == 3
    assert result.metrics.provider_total_duration_ns is None


def test_vllm_truncated_response_does_not_become_empty_findings(monkeypatch):
    profile = local.load_vlm_profile(
        json.dumps(
            {
                "schema_version": 2,
                "provider": "vllm",
                "model": "Qwen/Qwen2.5-VL-7B-Instruct",
                "deployment_digest": DIGEST,
            }
        )
    )
    _install_httpx_transport(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            json={
                "model": profile.model,
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"role": "assistant", "content": '{"findings":[]}'},
                    }
                ],
            },
        ),
    )
    with pytest.raises(local.VLMProviderUnavailable):
        local.inspect_approved_png(b"synthetic-png", profile)


@pytest.mark.parametrize(
    ("usage", "prompt_count", "completion_count"),
    [
        ({"prompt_tokens": 120, "completion_tokens": 18, "total_tokens": 138}, 120, 18),
        ({"prompt_tokens": 120}, 120, None),
        ({"completion_tokens": 0}, None, 0),
        (None, None, None),
    ],
)
def test_vllm_retains_optional_usage_counters(monkeypatch, usage, prompt_count, completion_count):
    profile = local.load_vlm_profile(
        json.dumps(
            {
                "schema_version": 2,
                "provider": "vllm",
                "model": "fixture/vision",
                "deployment_digest": DIGEST,
            }
        )
    )
    payload = {
        "model": profile.model,
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": '{"findings":[]}'},
            }
        ],
        "usage": usage,
    }
    _install_httpx_transport(monkeypatch, lambda request: httpx.Response(200, json=payload))

    result = local.inspect_approved_png(b"synthetic-png", profile)

    assert result.findings == []
    assert result.metrics.provider_prompt_eval_count == prompt_count
    assert result.metrics.provider_eval_count == completion_count
    assert result.metrics.provider_total_duration_ns is None
    assert result.metrics.provider_eval_duration_ns is None


@pytest.mark.parametrize(
    "usage",
    [
        [],
        {"prompt_tokens": True},
        {"completion_tokens": -1},
        {"prompt_tokens": 1.5},
        {"completion_tokens": "18"},
        {"prompt_tokens": 1_000_001},
        {"prompt_tokens": 120, "completion_tokens": 18, "total_tokens": 139},
        {"total_tokens": -1},
    ],
)
def test_vllm_rejects_invalid_usage_counters(monkeypatch, usage):
    profile = local.load_vlm_profile(
        json.dumps(
            {
                "schema_version": 2,
                "provider": "vllm",
                "model": "fixture/vision",
                "deployment_digest": DIGEST,
            }
        )
    )
    payload = {
        "model": profile.model,
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": '{"findings":[]}'},
            }
        ],
        "usage": usage,
    }
    _install_httpx_transport(monkeypatch, lambda request: httpx.Response(200, json=payload))

    with pytest.raises(local.VLMProviderUnavailable):
        local.inspect_approved_png(b"synthetic-png", profile)
