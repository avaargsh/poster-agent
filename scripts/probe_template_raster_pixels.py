"""Fingerprint encoded PNG and decoded RGBA for six pinned synthetic cases."""

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image

REFERENCE = "d1893d94cb8cabe69a95ebe6f4410f52345f17fa"
SCOPE = "synthetic_fixed_svg_pixel_probe"
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
FONT_SHA = "faa5f3656a78b2e2d450d27fe8382c778bc2b6bb5ea29c986664a6a435056ceb"


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def fingerprints(svg: str, png: bytes) -> dict:
    with Image.open(io.BytesIO(png), formats=["PNG"]) as img:
        return {
            "svg_sha256": sha(svg.encode()),
            "png_sha256": sha(png),
            "size": list(img.size),
            "rgba_sha256": sha(img.convert("RGBA").tobytes()),
        }


def classify(left: dict, right: dict) -> str:
    if left["svg_sha256"] != right["svg_sha256"]:
        return "svg_input_changed"
    pixels_match = left["size"] == right["size"] and left["rgba_sha256"] == right["rgba_sha256"]
    if left["png_sha256"] == right["png_sha256"]:
        if not pixels_match:
            raise ValueError("identical PNG digest with inconsistent decoded pixels")
        return "identical"
    return "png_bytes_only" if pixels_match else "decoded_pixels_differ"


def compare(left: dict, right: dict) -> dict:
    for evidence in (left, right):
        if (
            evidence.get("scope") != SCOPE
            or evidence.get("schema") != 1
            or evidence.get("source") != REFERENCE
            or len(evidence["cases"]) != 6
        ):
            raise ValueError("incompatible pinned probe evidence")
    if left["cases"].keys() != right["cases"].keys():
        raise ValueError("case sets differ")
    results = {}
    for case in sorted(left["cases"]):
        a, b = left["cases"][case], right["cases"][case]
        if a["layout"] != b["layout"]:
            raise ValueError("fixture layout differs")
        results[case] = classify(a, b)
    return {"scope": SCOPE, "schema": 1, "source": REFERENCE, "classification": results}


def collect() -> dict:
    def git(*args):
        return subprocess.check_output(["git", *args], text=True, timeout=10).strip()

    root = Path.cwd().resolve()
    if Path(git("rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("run from the root of the historical checkout")
    if git("rev-parse", "HEAD") != REFERENCE or git(
        "status", "--porcelain", "--untracked-files=all"
    ):
        raise ValueError("expected a clean pinned historical checkout")
    # The script is supplied by the candidate but imports the pinned historical renderer.
    sys.path.insert(0, str(root))
    from app.designs.brand_registry import load_brand_registry
    from app.designs.preview_font import configured_preview_font
    from app.designs.rasterization import rasterize_svg
    from evals.template_brand_benchmark import _run_baseline, build_cases

    os.environ.update(
        POSTER_TEMPLATE_PREVIEW_FONT_FILE=FONT,
        POSTER_TEMPLATE_PREVIEW_FONT_SHA256=FONT_SHA,
        POSTER_TEMPLATE_PREVIEW_FONT_INDEX="2",
        POSTER_TEMPLATE_PREVIEW_FONT_WEIGHT="700",
    )
    profile = configured_preview_font()
    if profile is None:
        raise ValueError("pinned preview font unavailable")
    registry = load_brand_registry(root / "docs/examples/brand-registry.synthetic.json")
    if len(registry.entries) != 1:
        raise ValueError("expected one synthetic brand")
    cases = {}
    for case in build_cases():
        cases.setdefault(case.template_pin.template_id, case)
    if len(cases) != 6:
        raise ValueError("expected six layouts")
    results = {}
    for layout, case in sorted(cases.items()):
        record = {}

        def raster(svg):
            artifact = rasterize_svg(svg)
            record.update(fingerprints(svg, artifact.png))
            return artifact

        baseline = _run_baseline(case, profile, registry.entries[0], raster)
        if not baseline["baseline_render_ok"]:
            raise ValueError(f"case {case.case_id}: {baseline['baseline_error']}")
        results[case.case_id] = {"layout": layout, **record}
    return {"scope": SCOPE, "schema": 1, "source": REFERENCE, "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("LOCAL", "HOSTED"))
    args = parser.parse_args()
    try:
        report = (
            compare(*(json.loads(p.read_text()) for p in args.compare))
            if args.compare
            else collect()
        )
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"raster pixel probe rejected: {exc}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
