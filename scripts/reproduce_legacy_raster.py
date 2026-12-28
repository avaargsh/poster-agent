"""Offline diagnostic: reproduce the pinned synthetic CairoSVG benchmark on Linux."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from scripts.run_controlled_template_benchmark import (
    BRAND,
    FONT,
    MANIFEST,
    PIN,
    REFERENCE,
    _sha,
    check_worktree,
    command,
)
from scripts.verify_template_benchmark_reference import verify

FREETYPE_SHA = "1e3b06a2f9a1288f4f30af4d014a1164b6747168a2d81c99ecebd978a4a33a16"
RGB_RULE_SHA = "e4cfc04f5fc5093d2ba20c40f8709c9dfc099997313d0f96bc8256597a15d057"
RGB_RULE = "10-sub-pixel-rgb.conf"
BOOTSTRAP = """
import ctypes, hashlib, runpy, sys
from pathlib import Path
from PIL import features
if features.version("freetype2") != "2.14.3":
    raise SystemExit("unexpected Pillow FreeType before Cairo initialization")
library = Path(sys.argv.pop(1))
digest = sys.argv.pop(1)
with library.open("rb") as stream:
    if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
        raise SystemExit("FreeType input changed before load")
ctypes.CDLL(str(library), mode=ctypes.RTLD_GLOBAL)
ctypes.CDLL("libharfbuzz.so.0", mode=ctypes.RTLD_GLOBAL)
sys.path.insert(0, str(Path.cwd()))
runpy.run_module("scripts.run_template_brand_benchmark", run_name="__main__")
maps = Path("/proc/self/maps").read_text().splitlines()
loaded = {line.split(maxsplit=5)[-1] for line in maps if "/" in line}
system_freetype = {item for item in loaded if Path(item).name.startswith("libfreetype.so.")}
if system_freetype != {str(library)} or features.version("freetype2") != "2.14.3":
    raise SystemExit("Cairo override did not preserve the independent Pillow font runtime")
"""


def require_pin(path: Path, pin: str) -> None:
    if not path.is_file() or path.stat().st_size > 32 * 1024 * 1024 or _sha(path) != pin:
        raise ValueError(f"invalid pinned input: {path.name}")


def private_fontconfig(system: Path, dest: Path, rgb_rule: Path) -> Path:
    """Copy the local config, replacing only its subpixel default."""
    require_pin(rgb_rule, RGB_RULE_SHA)
    rules = dest / "conf.d"
    rules.mkdir(parents=True)
    shutil.copyfile(system / "fonts.conf", dest / "fonts.conf")
    for rule in sorted((system / "conf.d").glob("*.conf")):
        if rule.is_file() and not rule.name.startswith("10-sub-pixel-"):
            shutil.copyfile(rule, rules / rule.name)
    shutil.copyfile(rgb_rule, rules / RGB_RULE)
    return dest / "fonts.conf"


def runtime_identity(root: Path, manifest: Path, env: dict) -> list:
    require_pin(manifest, PIN)
    expected = json.loads(manifest.read_text())["run_identity"][2:]
    digests = [f"{_sha(root / path)}  {path}" for path in ("uv.lock", FONT, BRAND)]
    versions = subprocess.check_output(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            "import sys, cairosvg, PIL; print('Python', sys.version.split()[0]); "
            "print('CairoSVG', cairosvg.__version__, 'Pillow', PIL.__version__)",
        ],
        cwd=root,
        env=env,
        text=True,
        timeout=30,
    ).splitlines()
    if digests + versions != expected:
        raise ValueError("historical environment identity mismatch")
    return expected


def reproduce(reference: Path, freetype: Path, rgb_rule: Path, output: Path) -> dict:
    if sys.platform != "linux":
        raise ValueError("the raster reproduction command requires Linux")
    reference, freetype, rgb_rule, output = (
        p.resolve() for p in (reference, freetype, rgb_rule, output)
    )
    src = Path(__file__).resolve().parents[1]
    if any(output == root or root in output.parents for root in (reference, src)):
        raise ValueError("output must be outside both checkouts")
    check_worktree(reference, REFERENCE)
    require_pin(freetype, FREETYPE_SHA)
    require_pin(rgb_rule, RGB_RULE_SHA)
    output.mkdir()
    home = output / "home"
    home.mkdir()
    config = private_fontconfig(Path("/etc/fonts"), output / "fontconfig", rgb_rule)
    library = output / "libfreetype.so.6.20.5"
    shutil.copyfile(freetype, library)
    env = {
        "PATH": os.defpath,
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
        "FONTCONFIG_PATH": str(config.parent),
        "FONTCONFIG_FILE": str(config),
    }
    manifest = src / MANIFEST
    identity = runtime_identity(reference, manifest, env)
    env.update(
        POSTER_TEMPLATE_PREVIEW_FONT_FILE=FONT,
        POSTER_TEMPLATE_PREVIEW_FONT_SHA256=identity[1].split()[0],
        POSTER_TEMPLATE_PREVIEW_FONT_INDEX="2",
        POSTER_TEMPLATE_PREVIEW_FONT_WEIGHT="700",
        POSTER_DESIGN_BRAND_REGISTRY_FILE=BRAND,
    )
    records = output / "records"
    records.mkdir()
    for cohort in ("regression", "challenge"):
        args = [
            sys.executable,
            "-I",
            "-B",
            "-c",
            BOOTSTRAP,
            str(library),
            FREETYPE_SHA,
            "--dataset",
            cohort,
            "--output-dir",
            str(records),
        ]
        if cohort == "challenge":
            args.append("--profile")
        command(args, reference, env, output / f"{cohort}.log")
    check_worktree(reference, REFERENCE)
    (records / "run_identity.txt").write_text(
        "\n".join([f"checked_out={REFERENCE}", f"source={REFERENCE}", *identity]) + "\n"
    )
    report = verify(manifest, PIN, records, REFERENCE, REFERENCE)
    (output / "verified_summary.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("reference-worktree", "freetype", "rgb-rule", "output-dir"):
        parser.add_argument(f"--{argument}", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = reproduce(args.reference_worktree, args.freetype, args.rgb_rule, args.output_dir)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"raster reproduction rejected: {exc}\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
