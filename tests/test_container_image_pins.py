"""Static guard for external FROM references; no build or model downloads."""

import re
import shlex
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _external_images(dockerfile: str) -> list[str]:
    stages = set()
    images = []
    for line in dockerfile.replace("\\\n", " ").splitlines():
        if not re.match(r"^\s*from\s", line, re.IGNORECASE):
            continue
        fields = shlex.split(line, comments=True)
        fields = [field for field in fields[1:] if not field.startswith("--platform=")]
        image = fields[0]
        if image.casefold() not in stages | {"scratch"}:
            images.append(image)
        if len(fields) == 3 and fields[1].casefold() == "as":
            stages.add(fields[2].casefold())
    return images


def test_external_from_images_are_digest_pinned():
    for name in ("Dockerfile", "deploy/model-prepare.Dockerfile"):
        images = _external_images((ROOT / name).read_text())
        assert images, f"no external images found in {name}"
        assert all(re.fullmatch(r"[^@]+@sha256:[0-9a-f]{64}", image) for image in images), (
            name,
            images,
        )


def test_from_inventory_distinguishes_build_stages_from_external_images():
    source = """
    # FROM fake:ignore
    FROM --platform=$BUILDPLATFORM python:latest AS base
    FROM base AS next
    FROM next
    FROM scratch
    FROM ghcr.io/example/helper:v1 AS tool
    """
    assert _external_images(source) == ["python:latest", "ghcr.io/example/helper:v1"]
