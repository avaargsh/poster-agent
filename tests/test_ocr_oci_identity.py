import copy
import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from scripts.verify_ocr_oci_identity import verify, verify_archive

PREFIX = "application/vnd.oci.image."
LAYOUT_INDEX = PREFIX + "index.v1+json"
IMAGE_MANIFEST = PREFIX + "manifest.v1+json"
IMAGE_CONFIG = PREFIX + "config.v1+json"
IMAGE_LAYER = PREFIX + "layer.v1.tar"
AMD64 = {"os": "linux", "architecture": "amd64"}


def put(root, value, media_type):
    raw = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True).encode()
    h = hashlib.sha256(raw).hexdigest()
    path = root / "blobs" / "sha256" / h
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(raw)
    return {"digest": "sha256:" + h, "mediaType": media_type, "size": len(raw)}


def index(root, members):
    return put(
        root,
        {"schemaVersion": 2, "mediaType": LAYOUT_INDEX, "manifests": members},
        LAYOUT_INDEX,
    )["digest"]


def fixture(root, *, config_platform=AMD64):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        content = b"local identity smoke fixture\n"
        entry = tarfile.TarInfo("fixture.txt")
        entry.size = len(content)
        archive.addfile(entry, io.BytesIO(content))
    layer = put(root, buf.getvalue(), IMAGE_LAYER)
    layers = [layer["digest"]]
    config = put(
        root,
        {
            **config_platform,
            "config": {},
            "rootfs": {"type": "layers", "diff_ids": layers},
        },
        IMAGE_CONFIG,
    )
    manifest = put(
        root,
        {
            "schemaVersion": 2,
            "mediaType": IMAGE_MANIFEST,
            "config": config,
            "layers": [layer],
        },
        IMAGE_MANIFEST,
    )
    manifest["platform"] = AMD64.copy()
    docker_id = index(root, [manifest])
    sbom = {
        "descriptor": {"version": "1.54.0"},
        "source": {"type": "image", "metadata": {"imageID": config["digest"]}},
    }
    (root / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}')
    (root / "index.json").write_bytes((root / "blobs" / "sha256" / docker_id[7:]).read_bytes())
    return docker_id, manifest, config, layers, sbom


class VerifyIdentity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.idx, self.manifest, self.config, self.layers, self.sbom = fixture(self.root)

    def check(self):
        return verify(self.root, self.idx, self.sbom, self.layers)

    def test_anchors_each_of_the_three_digests(self):
        result = self.check()
        self.assertEqual(result["docker_index_digest"], self.idx)
        self.assertEqual(result["runnable_manifest_digest"], self.manifest["digest"])
        self.assertEqual(result["image_config_digest"], self.config["digest"])
        self.assertTrue(result["docker_rootfs_matches"])

    def test_syft_config_digest_accepts_optional_prefix(self):
        self.sbom["source"]["metadata"]["imageID"] = self.config["digest"][7:]
        self.check()

    def test_cli_report_does_not_accept_index_or_manifest_as_config(self):
        for wrong in (self.idx, self.manifest["digest"]):
            with self.subTest(wrong=wrong):
                self.sbom["source"]["metadata"]["imageID"] = wrong
                with self.assertRaisesRegex(ValueError, "Syft imageID"):
                    self.check()

    def test_rejects_metadata_drift(self):
        for digest in (self.idx, self.manifest["digest"], self.config["digest"]):
            with self.subTest(digest=digest):
                path = self.root / "blobs" / "sha256" / digest[7:]
                original = path.read_bytes()
                path.write_bytes(original.replace(b'"', b"z", 1))
                with self.assertRaisesRegex(ValueError, "metadata bytes"):
                    self.check()
                path.write_bytes(original)

    def test_rejects_wrong_size(self):
        self.manifest["size"] += 1
        self.idx = index(self.root, [self.manifest])
        with self.assertRaisesRegex(ValueError, "metadata size"):
            self.check()

    def test_rejects_ambiguous_platform(self):
        self.idx = index(self.root, [self.manifest, copy.deepcopy(self.manifest)])
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.check()

    def test_excludes_non_runnable_attestations_and_other_platforms(self):
        attestation = {
            **self.manifest,
            "annotations": {
                "vnd.docker.reference.type": "attestation-manifest",
            },
        }
        arm = {**self.manifest, "platform": {"os": "linux", "architecture": "arm64"}}
        self.idx = index(self.root, [arm, attestation, self.manifest])
        self.check()

    def test_rejects_cross_platform_config(self):
        self.idx, _, _, self.layers, self.sbom = fixture(
            self.root,
            config_platform={"os": "linux", "architecture": "arm64"},
        )
        with self.assertRaisesRegex(ValueError, "wrong platform"):
            self.check()

    def test_rejects_docker_rootfs_drift(self):
        self.layers = ["sha256:" + "9" * 64]
        with self.assertRaisesRegex(ValueError, "RootFS"):
            self.check()

    def test_rejects_non_image_sbom(self):
        self.sbom["source"]["type"] = "directory"
        with self.assertRaisesRegex(ValueError, "image SBOM"):
            self.check()


class VerifyArchive(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.layout = self.root / "image"
        self.idx, self.manifest, _, self.layers, self.sbom = fixture(self.layout)
        self.archive = self.root / "image.tar"

    def make_archive(self, digest, duplicate=False):
        raw = json.dumps(
            {
                "schemaVersion": 2,
                "manifests": [
                    {
                        "mediaType": LAYOUT_INDEX,
                        "digest": digest,
                        "size": (self.layout / "blobs" / "sha256" / self.idx[7:]).stat().st_size,
                    }
                ],
            }
        ).encode()
        (self.layout / "index.json").write_bytes(raw)
        with tarfile.open(self.archive, "w") as archive:
            for item in self.layout.rglob("*"):
                if item.is_file():
                    archive.add(item, arcname=str(item.relative_to(self.layout)))
            if duplicate:
                archive.add(self.layout / "index.json", arcname="./index.json")

    def test_accepts_same_archive(self):
        self.make_archive(self.idx)
        result = verify_archive(self.archive, self.idx, self.sbom, self.layers)
        self.assertEqual(result["docker_index_digest"], self.idx)

    def test_rejects_different_outer_anchor(self):
        self.make_archive(self.manifest["digest"])
        with self.assertRaisesRegex(ValueError, "archive root"):
            verify_archive(self.archive, self.idx, self.sbom, self.layers)

    def test_rejects_duplicate_index_members(self):
        self.make_archive(self.idx, duplicate=True)
        with self.assertRaisesRegex(ValueError, "one regular archive"):
            verify_archive(self.archive, self.idx, self.sbom, self.layers)
