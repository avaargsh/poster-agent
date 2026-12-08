"""Compare private replay PNGs with an independently pinned historical manifest.

File identity only: does not attest render execution, editable snapshots or human work.
"""

import argparse
import hashlib
import io
import json
import re
from pathlib import Path

from PIL import Image


def _read(path: Path, limit: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"not a regular evidence file: {path.name}")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not 0 < len(raw) <= limit:
        raise ValueError("invalid evidence size")
    return raw


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate manifest field")
        result[key] = value
    return result


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", value)


def verify(reference: Path, expected_sha256: str, root: Path) -> dict:
    raw = _read(reference, 256 * 1024)
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("reference digest mismatch")
    data = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int:
        raise ValueError("invalid reference schema")
    cases = data.get("cases")
    if data["schema_version"] != 1 or not isinstance(cases, list) or len(cases) != 6:
        raise ValueError("expected six-layout reference")
    if root.is_symlink() or not root.is_dir():
        raise ValueError("invalid render directory")
    seen, layouts = set(), set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("invalid case")
        name, layout = case.get("case_id"), case.get("template")
        if not _identifier(name) or not _identifier(layout) or name in seen or layout in layouts:
            raise ValueError("invalid or duplicate case/layout")
        seen.add(name)
        layouts.add(layout)
        directory = root / name
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("invalid case directory")
        for side in ("baseline", "candidate"):
            entry = case.get(side)
            if not isinstance(entry, dict):
                raise ValueError("missing pipeline reference")
            width, height = entry.get("width"), entry.get("height")
            digest = entry.get("expected_png_sha256")
            if (
                type(width) is not int
                or type(height) is not int
                or not 1 <= width <= 4096
                or not 1 <= height <= 4096
                or width * height > 8_000_000
                or not isinstance(digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
            ):
                raise ValueError("invalid PNG reference")
            png = _read(directory / f"{side}.png", 24 * 1024 * 1024)
            if hashlib.sha256(png).hexdigest() != digest:
                raise ValueError(f"PNG digest mismatch: {name}/{side}")
            try:
                with Image.open(io.BytesIO(png), formats=["PNG"]) as image:
                    if image.size != (width, height) or getattr(image, "n_frames", 1) != 1:
                        raise ValueError("PNG dimensions or frame count mismatch")
                    image.verify()
                with Image.open(io.BytesIO(png), formats=["PNG"]) as image:
                    image.load()
            except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
                raise ValueError("invalid PNG evidence") from exc
    return {
        "scope": "png_file_identity_only",
        "reference_sha256": expected_sha256,
        "case_count": len(seen),
        "matched_pngs": 2 * len(seen),
        "render_execution_verified": False,
        "human_study_verified": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--reference-sha256", required=True)
    parser.add_argument("--render-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = verify(args.reference, args.reference_sha256, args.render_dir)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"replay rejected: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
