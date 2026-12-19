"""Reconstruct synthetic persisted initial snapshots with the historical CPU stack.

A successful check is not a human study, private-pack binding, or approval.
"""

import argparse
import hashlib
import json
import os
import platform
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.verify_template_replay import verify

_FILE_NAMES = {
    "lock": "uv.lock",
    "font": "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "brand": "docs/examples/brand-registry.synthetic.json",
}


def check_environment(*, identity, files, python, cairo, pillow):
    """Compare actual local files and package versions to the pinned reference."""
    if not isinstance(identity, list) or not all(isinstance(line, str) for line in identity):
        raise ValueError("invalid historical identity")
    expected_versions = [line for line in identity if line.startswith(("Python ", "CairoSVG "))]
    if len(expected_versions) != 2:
        raise ValueError("invalid historical identity")
    if set(expected_versions) != {f"Python {python}", f"CairoSVG {cairo} Pillow {pillow}"}:
        raise ValueError("runtime version mismatch")
    for label, historical_name in _FILE_NAMES.items():
        lines = [line for line in identity if line.endswith(f"  {historical_name}")]
        if len(lines) != 1:
            raise ValueError("invalid historical identity")
        with files[label].open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if lines[0] != f"{digest}  {historical_name}":
            raise ValueError(f"{label} digest mismatch")


def replay(reference: Path, expected: str, output: Path) -> dict:
    raw = reference.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("reference digest mismatch")
    manifest = json.loads(raw)
    if manifest.get("schema_version") != 1:
        raise ValueError("invalid historical reference")
    font_path = Path(os.environ["POSTER_TEMPLATE_PREVIEW_FONT_FILE"])
    brand_path = Path(os.environ["POSTER_DESIGN_BRAND_REGISTRY_FILE"])
    check_environment(
        identity=manifest["run_identity"],
        files={
            "lock": Path(__file__).resolve().parents[1] / "uv.lock",
            "font": font_path,
            "brand": brand_path,
        },
        python=platform.python_version(),
        cairo=version("CairoSVG"),
        pillow=version("Pillow"),
    )
    # Import the real application only after the historical environment passes.
    from app.designs.brand_registry import load_brand_registry
    from app.designs.native_template_candidate import compose_native_template_candidate
    from app.designs.preview_font import configured_preview_font
    from app.designs.rasterization import rasterize_svg
    from app.designs.rendering import render_svg
    from app.designs.service import DesignManager
    from app.designs.template_catalog import builtin_catalog
    from evals.template_brand_benchmark import _dataset_digest, build_cases

    profile = configured_preview_font()
    registry = load_brand_registry(brand_path)
    if profile is None or profile.index != 2 or profile.weight != 700 or len(registry.entries) != 1:
        raise ValueError("historical font or brand profile mismatch")
    catalog = builtin_catalog()
    cases = build_cases(catalog)
    if _dataset_digest(cases) != manifest["dataset_sha256"]:
        raise ValueError("dataset digest mismatch")
    selected = {}
    for case in cases:
        selected.setdefault(case.template_pin.template_id, case)
    if len(manifest["cases"]) != 6 or len(selected) != 6:
        raise ValueError("expected six layouts")
    if {item["template"] for item in manifest["cases"]} != set(selected):
        raise ValueError("template selection mismatch")
    policy = registry.entries[0]
    output.mkdir(parents=True, exist_ok=False)
    for item in manifest["cases"]:
        case = selected[item["template"]]
        if case.case_id != item["case_id"]:
            raise ValueError("case selection mismatch")
        native = compose_native_template_candidate(
            catalog,
            case.template_pin,
            title=case.title,
            price=case.price,
            product=case.product_bytes,
            cta=case.cta,
            profile=profile,
            registry=registry,
            brand_pin=policy.pin,
        )
        with TemporaryDirectory() as temp:
            root = Path(temp)
            manager = DesignManager(
                root / "study.sqlite3", root / "assets", brand_registry=registry
            )
            common = dict(
                brand_pin=policy.pin,
                title=case.title,
                price=case.price,
                product_bytes=case.product_bytes,
                cta=case.cta,
            )
            try:
                old = manager.create_branded(**common)
                new = manager.create_confirmed_template_candidate(
                    **common,
                    template_pin=case.template_pin,
                    profile=profile,
                    expected_preview_sha256=native.preview.receipt_sha256,
                )
            finally:
                manager.close()
            reopened = DesignManager(
                root / "study.sqlite3", root / "assets", brand_registry=registry
            )
            try:
                repository = reopened.repository()
                legacy = repository.get(old.document_id, revision=1)
                revision = repository.get_versioned_revision(new.document_id, revision=1)
                if legacy != old or revision.document != new:
                    raise ValueError("persisted snapshot mismatch")
                baseline = rasterize_svg(render_svg(legacy, assets=repository.read_assets(legacy)))
                directory = output / case.case_id
                directory.mkdir()
                (directory / "baseline.png").write_bytes(baseline.png)
                (directory / "candidate.png").write_bytes(revision.preview.png)
                (directory / "baseline.json").write_text(legacy.model_dump_json(), encoding="utf-8")
                (directory / "candidate.json").write_text(new.model_dump_json(), encoding="utf-8")
            finally:
                reopened.close()
    return verify(reference, expected, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--reference-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = replay(args.reference, args.reference_sha256, args.output_dir)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, f"reconstruction rejected: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
