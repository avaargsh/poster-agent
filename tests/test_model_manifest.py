"""Local snapshot manifests compare content against a separately trusted baseline."""

import pytest

from scripts.model_manifest import ManifestError, build_manifest, verify_manifest

MODEL = "Qwen/Qwen-Image"
REV = "a" * 40


@pytest.fixture
def cache(tmp_path):
    root = tmp_path / "hub" / "models--Qwen--Qwen-Image"
    snapshot = root / "snapshots" / REV
    snapshot.mkdir(parents=True)
    blobs = root / "blobs"
    blobs.mkdir()
    (blobs / "weights").write_bytes(b"weights")
    (snapshot / "model.safetensors").symlink_to("../../blobs/weights")
    (snapshot / "model_index.json").write_text("{}")
    return tmp_path, snapshot, blobs


def test_manifest_is_deterministic_and_verifies(cache):
    root, _, _ = cache
    manifest = build_manifest(root, MODEL, REV)
    assert manifest == build_manifest(root, MODEL, REV)
    assert [entry["path"] for entry in manifest["files"]] == [
        "model.safetensors",
        "model_index.json",
    ]
    report = verify_manifest(root, MODEL, REV, manifest)
    assert report["status"] == "MANIFEST_MATCH"
    assert report["remote_provenance_verified"] is False
    assert report["model_load_verified"] is False


def test_changed_weight_same_size_rejected(cache):
    root, _, blobs = cache
    manifest = build_manifest(root, MODEL, REV)
    (blobs / "weights").write_bytes(b"changed")
    with pytest.raises(ManifestError, match="mismatch"):
        verify_manifest(root, MODEL, REV, manifest)


def test_extra_file_rejected(cache):
    root, snapshot, _ = cache
    manifest = build_manifest(root, MODEL, REV)
    (snapshot / "extra.json").write_text("{}")
    with pytest.raises(ManifestError, match="mismatch"):
        verify_manifest(root, MODEL, REV, manifest)


def test_missing_optional_file_rejected(cache):
    root, snapshot, _ = cache
    path = snapshot / "optional.json"
    path.write_text("{}")
    manifest = build_manifest(root, MODEL, REV)
    path.unlink()
    with pytest.raises(ManifestError, match="mismatch"):
        verify_manifest(root, MODEL, REV, manifest)


def test_wrong_manifest_revision_rejected(cache):
    root, _, _ = cache
    manifest = build_manifest(root, MODEL, REV)
    manifest["revision"] = "b" * 40
    with pytest.raises(ManifestError, match="identity"):
        verify_manifest(root, MODEL, REV, manifest)


def test_escape_link_rejected(cache):
    root, snapshot, _ = cache
    (root / "outside").write_text("secret")
    (snapshot / "outside").symlink_to(root / "outside")
    with pytest.raises(ManifestError):
        build_manifest(root, MODEL, REV)


def test_hash_matches_weight_content(cache):
    import hashlib

    root, _, _ = cache
    manifest = build_manifest(root, MODEL, REV)
    assert manifest["files"][0]["sha256"] == hashlib.sha256(b"weights").hexdigest()


def test_malformed_baseline_rejected(cache):
    root, _, _ = cache
    with pytest.raises(ManifestError, match="identity"):
        verify_manifest(root, MODEL, REV, [])
