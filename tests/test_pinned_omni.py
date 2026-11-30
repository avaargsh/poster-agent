"""Fixed local snapshot paths and stable public model aliases for Omni."""

import pytest

from scripts.pinned_omni import OmniPinError, resolve_pin

REV = "a" * 40


@pytest.mark.parametrize(
    "profile,key,model",
    [
        ("generate", "POSTER_GENERATE_REVISION", "Qwen/Qwen-Image"),
        ("edit", "POSTER_EDIT_REVISION", "Qwen/Qwen-Image-Edit-2511"),
    ],
)
def test_pinned_path_uses_exact_model_and_revision(profile, key, model):
    pin = resolve_pin(profile, {key: REV})
    assert pin.model == model
    assert pin.revision == REV
    directory = model.replace("/", "--")
    assert pin.path == f"/root/.cache/huggingface/hub/models--{directory}/snapshots/{REV}"


def test_unconfigured_pin_keeps_default_mode():
    assert resolve_pin("generate", {}) is None


def test_manifest_requires_revision():
    with pytest.raises(OmniPinError, match="revision"):
        resolve_pin("edit", {"POSTER_EDIT_MANIFEST_SHA256": "c" * 64})


@pytest.mark.parametrize("revision", ["", "main", "a" * 39])
def test_invalid_revision_rejected(revision):
    with pytest.raises(OmniPinError):
        resolve_pin("generate", {"POSTER_GENERATE_REVISION": revision})


@pytest.mark.parametrize("model", ["../model", "Qwen/a--b", "Qwen/a..b", "/tmp/model"])
def test_invalid_model_rejected(model):
    with pytest.raises(OmniPinError):
        resolve_pin("generate", {"POSTER_GENERATE_REVISION": REV, "OMNI_GENERATION_MODEL": model})


def test_malformed_manifest_rejected():
    with pytest.raises(OmniPinError, match="manifest"):
        resolve_pin("edit", {"POSTER_EDIT_REVISION": REV, "POSTER_EDIT_MANIFEST_SHA256": ""})
