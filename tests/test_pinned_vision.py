"""Check the ordinary vLLM pinned/offline serving contract without a GPU."""

import json

import pytest

from scripts.pinned_vision import PinnedVisionError, check_pin, validate_pin

REV = "a" * 40
MODEL = "Qwen/Qwen2.5-VL-7B-Instruct"


def test_pin_returns_exact_public_model_and_revision():
    assert validate_pin(MODEL, REV) == (MODEL, REV)


@pytest.mark.parametrize("revision", ["", "main", "v1", "a" * 39, "A" * 40])
def test_moving_revision_rejected(revision):
    with pytest.raises(PinnedVisionError):
        validate_pin(MODEL, revision)


@pytest.mark.parametrize("model", ["", "/tmp/model", "../model", "http://example.com/model"])
def test_non_repository_model_rejected(model):
    with pytest.raises(PinnedVisionError):
        validate_pin(model, REV)


def test_preflight_checks_exact_snapshot_without_network(monkeypatch):
    calls = []
    monkeypatch.setattr("scripts.pinned_vision.check_cache", lambda **kwargs: None)

    def run(args):
        calls.append(args)
        return json.dumps({"status": "SNAPSHOT_STRUCTURE_OK", "model": MODEL, "revision": REV})

    report = check_pin(MODEL, REV, run=run)
    assert calls[0][-3:] == ["/cache", MODEL, REV]
    assert "--network=none" in calls[0]
    assert "--pull=never" in calls[0]
    assert report["snapshot_structure_verified"] is True
    assert report["model_load_verified"] is False


def test_preflight_rejects_mismatched_snapshot(monkeypatch):
    monkeypatch.setattr("scripts.pinned_vision.check_cache", lambda **kwargs: None)

    def run(args):
        return json.dumps(
            {"status": "SNAPSHOT_STRUCTURE_OK", "model": MODEL, "revision": "b" * 40}
        )

    with pytest.raises(PinnedVisionError, match="does not match"):
        check_pin(MODEL, REV, run=run)
