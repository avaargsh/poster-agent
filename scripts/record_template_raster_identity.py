"""Record Linux CPU raster inputs before the synthetic benchmark, not an attestation."""

import hashlib
import json
import re
import subprocess
from pathlib import Path

FAMILY = "Noto Sans CJK SC"
_LIBRARY = re.compile(r"^(lib(?:cairo|freetype|fontconfig|pixman-1|png16)\.so)(?:\.|$)")


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def font_match(style: str) -> dict:
    result = subprocess.run(
        [
            "fc-match",
            "--format",
            "%{family}\n%{style}\n%{index}\n%{file}\n",
            f"{FAMILY}:style={style}",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    family, matched_style, index, path = result.stdout.splitlines()
    resolved = Path(path).resolve(strict=True)
    return {
        "requested_style": style,
        "matched_family": family,
        "matched_style": matched_style,
        "exact_family_and_style": FAMILY in family.split(",") and style in matched_style.split(","),
        "file_name": resolved.name,
        "face_index": int(index),
        "file_sha256": file_sha256(resolved),
        "fontconfig_diagnostic_present": bool(result.stderr.strip()),
    }


def mapped_libraries(lines: list[str]) -> dict:
    libraries = {}
    for line in lines:
        fields = line.split(maxsplit=5)
        if len(fields) != 6 or not fields[5].startswith("/"):
            continue
        path = Path(fields[5])
        match = _LIBRARY.match(path.name)
        if match:
            libraries[path] = match[1]
    return {
        path.name: {"kind": kind, "sha256": file_sha256(path)}
        for path, kind in sorted(libraries.items())
    }


def collect() -> dict:
    import cairocffi
    import cairosvg

    # Force the text backend to load before measuring shared-library identities.
    cairosvg.svg2png(
        bytestring=(
            '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32">'
            f'<text x="0" y="18" font-family="{FAMILY}">中</text></svg>'
        ).encode()
    )
    return {
        "schema": 1,
        "scope": "synthetic_linux_raster_diagnostics",
        "fontconfig_matches_are_not_glyph_attestation": True,
        "cairo_version": cairocffi.cairo_version_string(),
        "cairosvg_version": cairosvg.__version__,
        "requested_font_family": FAMILY,
        "fontconfig_matches": [font_match(style) for style in ("Regular", "Bold")],
        "native_libraries": mapped_libraries(Path("/proc/self/maps").read_text().splitlines()),
    }


if __name__ == "__main__":
    # Diagnostics are best-effort; the unchanged historical verification is the gate.
    try:
        report = collect()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        report = {
            "schema": 1,
            "scope": "synthetic_linux_raster_diagnostics",
            "error": type(exc).__name__,
        }
    print(json.dumps(report, indent=2, sort_keys=True))
