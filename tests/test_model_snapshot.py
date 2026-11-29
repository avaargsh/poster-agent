"""Offline Hugging Face snapshot structure checks, without model downloads."""

import pytest

from scripts.model_snapshot import SnapshotError, inspect_snapshot

REV = "a" * 40


def fixture_cache(tmp_path):
    repo = tmp_path / "hub" / "models--Qwen--Qwen-Image"
    blobs = repo / "blobs"
    snapshot = repo / "snapshots" / REV
    blobs.mkdir(parents=True)
    snapshot.mkdir(parents=True)
    (blobs / "config").write_text("{}")
    (blobs / "weights").write_bytes(b"synthetic weights")
    (snapshot / "model_index.json").symlink_to("../../blobs/config")
    (snapshot / "model.safetensors").symlink_to("../../blobs/weights")
    return repo, snapshot


def test_snapshot_counts_files_without_claiming_integrity(tmp_path):
    fixture_cache(tmp_path)
    result = inspect_snapshot(tmp_path, "Qwen/Qwen-Image", REV)
    assert result["status"] == "SNAPSHOT_STRUCTURE_OK"
    assert result["file_count"] == 2
    assert result["model_load_verified"] is False
    assert result["content_integrity_verified"] is False


@pytest.mark.parametrize("revision", ["main", "a" * 39, "../other"])
def test_revision_must_be_full_commit(tmp_path, revision):
    with pytest.raises(SnapshotError, match="revision"):
        inspect_snapshot(tmp_path, "Qwen/Qwen-Image", revision)


def test_missing_revision_is_not_downloaded(tmp_path):
    fixture_cache(tmp_path)
    with pytest.raises(SnapshotError, match="missing"):
        inspect_snapshot(tmp_path, "Qwen/Qwen-Image", "b" * 40)


def test_dangling_blob_rejected(tmp_path):
    repo, _ = fixture_cache(tmp_path)
    (repo / "blobs" / "weights").unlink()
    with pytest.raises(SnapshotError):
        inspect_snapshot(tmp_path, "Qwen/Qwen-Image", REV)


def test_link_outside_repository_rejected(tmp_path):
    _, snapshot = fixture_cache(tmp_path)
    secret = tmp_path / "secret"
    secret.write_text("private")
    (snapshot / "escape").symlink_to(secret)
    with pytest.raises(SnapshotError):
        inspect_snapshot(tmp_path, "Qwen/Qwen-Image", REV)


def test_directory_symlink_rejected(tmp_path):
    repo, snapshot = fixture_cache(tmp_path)
    (snapshot / "dir").symlink_to(repo / "blobs", target_is_directory=True)
    with pytest.raises(SnapshotError):
        inspect_snapshot(tmp_path, "Qwen/Qwen-Image", REV)


def test_missing_config_rejected(tmp_path):
    _, snapshot = fixture_cache(tmp_path)
    (snapshot / "model_index.json").unlink()
    with pytest.raises(SnapshotError, match="config"):
        inspect_snapshot(tmp_path, "Qwen/Qwen-Image", REV)


def test_missing_weight_rejected(tmp_path):
    _, snapshot = fixture_cache(tmp_path)
    (snapshot / "model.safetensors").unlink()
    with pytest.raises(SnapshotError, match="weight"):
        inspect_snapshot(tmp_path, "Qwen/Qwen-Image", REV)


def test_regular_files_supported(tmp_path):
    _, snapshot = fixture_cache(tmp_path)
    (snapshot / "model.safetensors").unlink()
    (snapshot / "model.safetensors").write_bytes(b"copied weight")
    assert inspect_snapshot(tmp_path, "Qwen/Qwen-Image", REV)["file_count"] == 2
