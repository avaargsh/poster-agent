"""Check the ordinary vLLM pinned/offline serving contract without a GPU."""

import pytest

from scripts.pinned_vision import PinnedVisionError, validate_pin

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
