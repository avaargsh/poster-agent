"""Every pinned cache consumer must reject ambiguous Hugging Face identifiers."""

import pytest

from scripts.model_prepare import PrepareError, prepare_model
from scripts.model_snapshot import SnapshotError, inspect_snapshot
from scripts.pinned_omni import OmniPinError, resolve_pin
from scripts.pinned_vision import PinnedVisionError, validate_pin

REV = "a" * 40


@pytest.mark.parametrize("model", ["a--b/c", "a/b--c", "a/b..c", "a/b.", "a-/b", "a/" + "b" * 97])
def test_all_consumers_reject_invalid_model_identity(tmp_path, model):
    with pytest.raises(SnapshotError, match="identifier"):
        inspect_snapshot(tmp_path, model, REV)
    with pytest.raises(PinnedVisionError, match="identifier"):
        validate_pin(model, REV)
    with pytest.raises(OmniPinError, match="identifier"):
        resolve_pin("generate", {"OMNI_GENERATION_MODEL": model, "POSTER_GENERATE_REVISION": REV})

    def unexpected(**kwargs):
        pytest.fail("invalid repository identifier reached downloader")

    with pytest.raises(PrepareError, match="identifier"):
        prepare_model(tmp_path, model, REV, min_free_bytes=1, download=unexpected)


def test_colliding_cache_name_cannot_be_accepted_as_either_repository(tmp_path):
    # Both invalid identifiers map to the same legacy cache directory.
    snapshot = tmp_path / "hub" / "models--a--b--c" / "snapshots" / REV
    snapshot.mkdir(parents=True)
    (snapshot / "config.json").write_text("{}")
    (snapshot / "model.safetensors").write_bytes(b"synthetic")
    for model in ("a--b/c", "a/b--c"):
        with pytest.raises(SnapshotError, match="identifier"):
            inspect_snapshot(tmp_path, model, REV)


@pytest.mark.parametrize(
    "model",
    ["Qwen/Qwen-Image", "Qwen/Qwen-Image-Edit-2511", "Qwen/Qwen2.5-VL-7B-Instruct"],
)
def test_existing_model_identifiers_remain_supported(model):
    assert validate_pin(model, REV) == (model, REV)
    assert resolve_pin(
        "generate", {"OMNI_GENERATION_MODEL": model, "POSTER_GENERATE_REVISION": REV}
    ).model == model
