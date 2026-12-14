"""Verify the OCI index → linux/amd64 manifest → config for a pinned OCR scan."""

import argparse
import hashlib
import json
import re
import tarfile
from pathlib import Path

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
INDEX = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}
MANIFEST = {
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
}
CONFIG = {
    "application/vnd.oci.image.config.v1+json",
    "application/vnd.docker.container.image.v1+json",
}
PLATFORM = {"os": "linux", "architecture": "amd64"}
MAX_METADATA_BYTES = 2 * 1024 * 1024


def _read_archive_metadata(archive, name):
    members = [m for m in archive.getmembers() if m.name in (name, "./" + name)]
    if len(members) != 1 or not members[0].isfile():
        raise ValueError(f"expected one regular archive metadata member: {name}")
    member = members[0]
    if not 0 < member.size <= MAX_METADATA_BYTES:
        raise ValueError("metadata size outside bounds")
    with archive.extractfile(member) as stream:
        return stream.read(MAX_METADATA_BYTES + 1)


def _metadata(root, digest, expected_size=None):
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError("expected a canonical SHA-256 digest")
    name = f"blobs/sha256/{digest[7:]}"
    if isinstance(root, tarfile.TarFile):
        raw = _read_archive_metadata(root, name)
    else:
        with (root / name).open("rb") as stream:
            raw = stream.read(MAX_METADATA_BYTES + 1)
    if len(raw) > MAX_METADATA_BYTES or (expected_size is not None and len(raw) != expected_size):
        raise ValueError("metadata size does not match its descriptor")
    if "sha256:" + hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("metadata bytes do not match their digest")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("metadata JSON must be an object")
    return value


def _descriptor_metadata(root, descriptor, media_types):
    if descriptor["mediaType"] not in media_types:
        raise ValueError("unexpected descriptor media type")
    size = descriptor["size"]
    if type(size) is not int or not 0 < size <= MAX_METADATA_BYTES:
        raise ValueError("invalid descriptor metadata size")
    return _metadata(root, descriptor["digest"], size)


def verify(root, docker_id, sbom, docker_layers):
    index = _metadata(root, docker_id)
    if index.get("schemaVersion") != 2 or index.get("mediaType") not in INDEX:
        raise ValueError("Docker ID does not identify a supported image index")
    choices = [
        item
        for item in index["manifests"]
        if all(item.get("platform", {}).get(k) == v for k, v in PLATFORM.items())
        and item.get("platform", {}).get("variant") in (None, "", "v1")
        and item.get("mediaType") in MANIFEST
        and not item.get("artifactType")
        and item.get("annotations", {}).get("vnd.docker.reference.type") != "attestation-manifest"
    ]
    if len(choices) != 1:
        raise ValueError("expected exactly one runnable linux/amd64 manifest")
    descriptor = choices[0]
    manifest = _descriptor_metadata(root, descriptor, MANIFEST)
    if manifest.get("schemaVersion") != 2 or manifest.get("mediaType") != descriptor["mediaType"]:
        raise ValueError("runnable manifest metadata does not match its descriptor")
    config_descriptor = manifest["config"]
    config = _descriptor_metadata(root, config_descriptor, CONFIG)
    if any(config.get(k) != v for k, v in PLATFORM.items()):
        raise ValueError("image configuration has the wrong platform")
    rootfs = config["rootfs"]
    if (
        not isinstance(docker_layers, list)
        or not docker_layers
        or not all(isinstance(x, str) and DIGEST.fullmatch(x) for x in docker_layers)
        or rootfs.get("type") != "layers"
        or rootfs.get("diff_ids") != docker_layers
        or len(manifest["layers"]) != len(docker_layers)
    ):
        raise ValueError("Docker RootFS does not match the image configuration")
    source = sbom["source"]
    if source.get("type") != "image" or sbom["descriptor"].get("version") != "1.54.0":
        raise ValueError("expected a Syft 1.54.0 image SBOM")
    config_id = config_descriptor["digest"]
    if source["metadata"].get("imageID") not in (config_id, config_id[7:]):
        raise ValueError("Syft imageID does not match the verified config digest")
    return {
        "docker_index_digest": docker_id,
        "runnable_manifest_digest": descriptor["digest"],
        "image_config_digest": config_id,
        "platform": "linux/amd64",
        "docker_rootfs_matches": True,
    }


def verify_archive(path, docker_id, sbom, docker_layers):
    with tarfile.open(path, "r:") as archive:
        outer = json.loads(_read_archive_metadata(archive, "index.json"))
        roots = outer["manifests"]
        if outer.get("schemaVersion") != 2 or len(roots) != 1:
            raise ValueError("expected one exported image root")
        descriptor = roots[0]
        if descriptor["digest"] != docker_id:
            raise ValueError("archive root does not match the recorded Docker image index")
        _descriptor_metadata(archive, descriptor, INDEX)
        return verify(archive, docker_id, sbom, docker_layers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image_archive", type=Path)
    parser.add_argument("docker_id")
    parser.add_argument("syft_json", type=Path)
    parser.add_argument("docker_layers_json", type=Path)
    args = parser.parse_args()
    try:
        evidence = verify_archive(
            args.image_archive,
            args.docker_id,
            json.loads(args.syft_json.read_text()),
            json.loads(args.docker_layers_json.read_text()),
        )
    except (OSError, KeyError, TypeError, ValueError, AttributeError, tarfile.TarError) as error:
        parser.exit(1, f"OCR image identity could not be verified: {error}\n")
    print(json.dumps(evidence, sort_keys=True))


if __name__ == "__main__":
    main()
