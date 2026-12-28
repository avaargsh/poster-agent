"""Run the paired 30-brief × 2-variant template/brand benchmark.

The CLI deliberately requires an operator-pinned local font and Brand Kit
registry. It uses CairoSVG for the legacy SVG baseline and the current Pillow
compositor for the measured six-template candidate path.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from app.designs.brand_registry import load_brand_registry
from app.designs.preview_font import configured_preview_font
from app.designs.rasterization import rasterize_svg
from evals.template_brand_benchmark import run_benchmark, write_report
from evals.template_brand_profile import deterministic_rows, profile_call


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare the fixed square template with the six-template Brand Kit pipeline"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/eval_runs/template_brand_benchmark"),
    )
    parser.add_argument("--dataset", choices=("regression", "challenge"), default="regression")
    parser.add_argument("--profile", action="store_true", help="Run a separate cProfile repeat")
    args = parser.parse_args()

    profile = configured_preview_font()
    if profile is None:
        parser.error(
            "set the POSTER_TEMPLATE_PREVIEW_FONT_FILE/SHA256/INDEX/WEIGHT variables "
            "to an operator-pinned Noto Sans CJK SC Bold face"
        )
    registry_value = os.environ.get("POSTER_DESIGN_BRAND_REGISTRY_FILE")
    if not registry_value:
        parser.error("POSTER_DESIGN_BRAND_REGISTRY_FILE must point to an operator-owned registry")
    registry_path = Path(registry_value)
    if not registry_path.is_file():
        parser.error("configured Brand Kit registry file does not exist")
    try:
        registry = load_brand_registry(registry_path)
    except Exception as exc:
        parser.error(f"configured Brand Kit registry is unavailable ({type(exc).__name__})")
    if len(registry.entries) != 1:
        parser.error("benchmark requires exactly one explicit synthetic Brand Kit entry")

    policy = registry.entries[0]
    report = run_benchmark(profile, policy, rasterizer=rasterize_svg, dataset=args.dataset)
    output_dir = args.output_dir / "challenge" if args.dataset == "challenge" else args.output_dir
    summary_path, cases_path = write_report(report, output_dir)
    print(
        json.dumps(
            {
                "dataset_id": report["dataset_id"],
                "dataset_sha256": report["dataset_sha256"],
                "case_count": report["case_count"],
                "unique_briefs": report["unique_briefs"],
                "variants_per_brief": report["variants_per_brief"],
                "candidate_template_distribution": report["candidate_template_distribution"],
                "fixed_template_baseline": report["pipelines"]["fixed_template_baseline"],
                "template_brand_candidate": report["pipelines"]["template_brand_candidate"],
                "model_calls": report["model_calls"],
                "manual_correction_steps": report["measurement_limits"]["manual_correction_steps"],
                "real_ocr_accuracy": report["measurement_limits"]["real_ocr_accuracy"],
                "summary_path": str(summary_path),
                "cases_path": str(cases_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if args.dataset == "regression" and any(
        pipeline["render"]["successes"] != report["case_count"]
        or pipeline["render"]["png_count"] != report["case_count"]
        for pipeline in report["pipelines"].values()
    ):
        parser.exit(1, "benchmark did not render a valid PNG for every case; reports retained\n")
    if args.profile:
        repeated, diagnostics = profile_call(
            lambda: run_benchmark(profile, policy, rasterizer=rasterize_svg, dataset=args.dataset)
        )
        diagnostics["dataset_sha256"] = report["dataset_sha256"]
        same_dataset = repeated["dataset_sha256"] == report["dataset_sha256"]
        same_rows = deterministic_rows(repeated) == deterministic_rows(report)
        diagnostics["repeat_matches"] = same_dataset and same_rows
        profile_path = output_dir / "template_brand_profile.json"
        profile_path.write_text(
            json.dumps(diagnostics, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(f"Separate profile: {profile_path}")
        print(json.dumps(diagnostics, ensure_ascii=False, indent=2))
        if not diagnostics["repeat_matches"]:
            parser.exit(1, "profile repeat diverged from ordinary benchmark; reports retained\n")
    if args.dataset == "challenge":
        print(
            "NOTICE: challenge collection is diagnostic; render failures are reported, not waived."
        )
    print(
        "NOTICE: synthetic-only CPU benchmark; manual correction, real OCR/VLM quality "
        "and production latency remain unmeasured."
    )


if __name__ == "__main__":
    main()
