"""Pinned model preparation must not resolve moving revisions or silently download."""

import pytest

from scripts.model_prepare import PrepareError, prepare_model

REV = "a" * 40


def downloader(cache, calls):
    def download(**kwargs):
        calls.append(kwargs)
        snapshot = cache / "hub" / "models--Qwen--Qwen-Image" / "snapshots" / REV
        snapshot.mkdir(parents=True)
        (snapshot / "model_index.json").write_text("{}")
        (snapshot / "model.safetensors").write_bytes(b"synthetic")
        return str(snapshot)

    return download


def test_explicit_download_requests_exact_public_revision(tmp_path):
    calls = []
    result = prepare_model(
        tmp_path, "Qwen/Qwen-Image", REV, min_free_bytes=1, download=downloader(tmp_path, calls)
    )
    assert calls == [
        {
            "repo_id": "Qwen/Qwen-Image",
            "revision": REV,
            "cache_dir": str(tmp_path / "hub"),
            "endpoint": "https://huggingface.co",
            "token": False,
            "max_workers": 2,
        }
    ]
    assert result["status"] == "SNAPSHOT_STRUCTURE_OK"
    assert result["model_load_verified"] is False
    assert result["remote_manifest_verified"] is False


@pytest.mark.parametrize("revision", ["main", "a" * 39, "../main"])
def test_moving_or_invalid_revision_never_downloads(tmp_path, revision):
    calls = []
    with pytest.raises(PrepareError):
        prepare_model(
            tmp_path,
            "Qwen/Qwen-Image",
            revision,
            min_free_bytes=1,
            download=downloader(tmp_path, calls),
        )
    assert not calls


def test_disk_floor_blocks_before_download(tmp_path):
    calls = []
    with pytest.raises(PrepareError, match="free"):
        prepare_model(
            tmp_path,
            "Qwen/Qwen-Image",
            REV,
            min_free_bytes=10**30,
            download=downloader(tmp_path, calls),
        )
    assert not calls


def test_returned_wrong_revision_rejected(tmp_path):
    with pytest.raises(PrepareError, match="snapshot path"):
        prepare_model(
            tmp_path,
            "Qwen/Qwen-Image",
            REV,
            min_free_bytes=1,
            download=lambda **kwargs: str(tmp_path),
        )


def test_missing_cache_directory_not_created(tmp_path):
    target = tmp_path / "missing"
    with pytest.raises(PrepareError):
        prepare_model(target, "Qwen/Qwen-Image", REV, min_free_bytes=1)
    assert not target.exists()


def test_download_failure_not_retried(tmp_path):
    calls = []

    def fail(**kwargs):
        calls.append(kwargs)
        raise RuntimeError("private provider detail")

    with pytest.raises(PrepareError, match="download failed"):
        prepare_model(tmp_path, "Qwen/Qwen-Image", REV, min_free_bytes=1, download=fail)
    assert len(calls) == 1
