"""Paired synthetic benchmark for the fixed-template and brand-template pipelines.

This measures deterministic local rendering and policy contracts only. It does
not measure real OCR/VLM accuracy, customer quality, human effort or production
latency. The baseline and candidate use different renderers; that difference is
reported explicitly rather than hidden.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import json
import math
import time
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Callable
from xml.etree.ElementTree import ParseError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring
from PIL import Image, ImageColor

from app.designs.brand_kit import (
    BrandPolicy,
    apply_brand_to_new_design,
    validate_brand_document,
)
from app.designs.font_profile import FontProfile, FontProfileError
from app.designs.models import AssetRef, DesignDocument, TextNode, format_price_text
from app.designs.poster_composite import compose_branded_template_png
from app.designs.rendering import render_svg
from app.designs.slot_binding import bind_slots
from app.designs.template_catalog import Catalog, builtin_catalog
from app.designs.template_identity import TemplateBinding, TemplateInputs, document_identity
from app.designs.templates import create_template
from evals.template_brand_analysis import case_findings, paired_analysis
from evals.template_brand_challenge import challenge_specs

DATASET_ID = "poster-agent/template-brand-paired-synthetic-v1"
CHALLENGE_DATASET_ID = "poster-agent/template-brand-challenge-v1"
_BRIEF_COUNT = 30
_VARIANTS = ("A", "B")
_PRODUCT_COLORS = (
    "#dc2626",
    "#2563eb",
    "#16a34a",
    "#9333ea",
    "#ea580c",
    "#ca8a04",
)
_SVG_NS = "{http://www.w3.org/2000/svg}"
_DATA_URI_PREFIX = "data:image/png;base64,"


@dataclass(frozen=True)
class SyntheticCase:
    case_id: str
    brief_id: str
    variant: str
    title: str
    price: Decimal
    cta: str
    product_color: str
    product_bytes: bytes
    product_sha256: str
    template_pin: TemplateBinding

    @property
    def product_asset_id(self) -> str:
        return "asset_" + self.product_sha256[:48]

    def manifest(self) -> dict:
        return {
            "case_id": self.case_id,
            "brief_id": self.brief_id,
            "variant": self.variant,
            "title": self.title,
            "price": format(self.price, ".2f"),
            "cta": self.cta,
            "product_color": self.product_color,
            "product_sha256": self.product_sha256,
            "template": {
                "template_id": self.template_pin.template_id,
                "version": self.template_pin.version,
                "digest": self.template_pin.digest,
            },
        }


def _product_png(color: str, size: tuple[int, int] = (48, 64)) -> bytes:
    stream = BytesIO()
    with Image.new("RGB", size, color) as image:
        image.save(stream, format="PNG", optimize=False)
    return stream.getvalue()


def build_cases(catalog: Catalog | None = None) -> tuple[SyntheticCase, ...]:
    """Build 30 deterministic synthetic briefs with two variants each.

    The candidate variants are evenly distributed over the six original
    built-in layouts. The fixed-template baseline remains square-promo-v1.
    """
    selected_catalog = catalog or builtin_catalog()
    pins = selected_catalog.bindings()
    if len(pins) != 6:
        raise ValueError("benchmark requires the six built-in template bindings")

    cases = []
    for index in range(_BRIEF_COUNT):
        brief_id = f"brief-{index + 1:02d}"
        price = Decimal(f"{19 + index * 3}.{(index * 17) % 100:02d}")
        color = _PRODUCT_COLORS[index % len(_PRODUCT_COLORS)]
        product = _product_png(color)
        product_sha256 = hashlib.sha256(product).hexdigest()
        variants = (
            ("新品" * (3 + index % 5) + f"{index + 1:02d}" + "立即选购", "立即选购"),
            ("立即选购" * (1 + index % 3) + f"{index + 1:02d}" + "新品", "选购新品"),
        )
        for variant_index, (title, cta) in enumerate(variants):
            template_pin = pins[(index * len(_VARIANTS) + variant_index) % len(pins)]
            variant = _VARIANTS[variant_index]
            cases.append(
                SyntheticCase(
                    case_id=f"{brief_id}-{variant}",
                    brief_id=brief_id,
                    variant=variant,
                    title=title,
                    price=price,
                    cta=cta,
                    product_color=color,
                    product_bytes=product,
                    product_sha256=product_sha256,
                    template_pin=template_pin,
                )
            )
    return tuple(cases)


def build_challenge_cases() -> tuple[SyntheticCase, ...]:
    """Create a fixed, independently identified cohort from valid boundary inputs."""
    pins = builtin_catalog().bindings()
    if len(pins) != 6:
        raise ValueError("challenge requires the six built-in template bindings")
    cases = []
    for spec in challenge_specs():
        color = _PRODUCT_COLORS[spec.template_index]
        product = _product_png(color, spec.product_size)
        cases.append(
            SyntheticCase(
                case_id=spec.case_id,
                brief_id=spec.brief_id,
                variant=spec.variant,
                title=spec.title,
                price=spec.price,
                cta=spec.cta,
                product_color=color,
                product_bytes=product,
                product_sha256=hashlib.sha256(product).hexdigest(),
                template_pin=pins[spec.template_index],
            )
        )
    return tuple(cases)


def _dataset_digest(cases: tuple[SyntheticCase, ...]) -> str:
    raw = json.dumps(
        [case.manifest() for case in cases],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _baseline_text_overflow(document, profile: FontProfile) -> bool | None:
    """Measure legacy SVG text lines against their declared node rectangles."""
    try:
        for node in document.nodes:
            if not isinstance(node, TextNode):
                continue
            if node.font_family != profile.family or node.font_weight != profile.weight:
                return None
            if node.text_anchor != "start":
                return None
            font = profile.font(int(node.font_size))
            for line in node.lines:
                profile.require_text(line.text)
                left, top, right, bottom = font.getbbox(line.text, anchor="ls")
                measured_right = max(right, math.ceil(font.getlength(line.text)))
                if (
                    line.x + left < node.x
                    or line.x + measured_right > node.x + node.width
                    or line.y + top < node.y
                    or line.y + bottom > node.y + node.height
                ):
                    return True
    except FontProfileError:
        return None
    return False


def _embedded_product_matches(svg: str, raw: bytes) -> bool:
    """Check that the fixed-template SVG embeds the exact source product pixels."""
    try:
        root = fromstring(svg, forbid_dtd=True, forbid_entities=True, forbid_external=True)
        images = list(root.iter(_SVG_NS + "image"))
        if len(images) != 1:
            return False
        href = images[0].attrib.get("href", "")
        if not href.startswith(_DATA_URI_PREFIX):
            return False
        embedded = base64.b64decode(href[len(_DATA_URI_PREFIX) :], validate=True)
        with Image.open(BytesIO(raw)) as source, Image.open(BytesIO(embedded)) as rendered:
            source.load()
            rendered.load()
            return (
                source.size == rendered.size
                and source.convert("RGBA").tobytes() == rendered.convert("RGBA").tobytes()
            )
    except (ParseError, DefusedXmlException, ValueError, OSError):
        return False


def _run_baseline(
    case: SyntheticCase,
    profile: FontProfile,
    policy: BrandPolicy,
    rasterizer: Callable[[str], object] | None,
) -> dict:
    started = time.perf_counter()
    result = {
        "baseline_slot_valid": False,
        "baseline_text_overflow": None,
        "baseline_brand_compliance": False,
        "baseline_protected_invariants": False,
        "baseline_render_ok": False,
        "baseline_png_sha256": None,
        "baseline_rasterizer": "constrained-svg-only",
        "baseline_error": None,
    }
    try:
        document = create_template(
            title=case.title,
            price=case.price,
            product_asset_id=case.product_asset_id,
            cta=case.cta,
        )
        # A template contains an unbound asset placeholder. Bind the exact PNG
        # as the production repository does before applying protected brand policy.
        product_ref = AssetRef(
            asset_id=case.product_asset_id,
            sha256=hashlib.sha256(case.product_bytes).hexdigest(),
            media_type="image/png",
            byte_size=len(case.product_bytes),
        )
        if product_ref.sha256 != case.product_sha256:
            raise ValueError("synthetic product digest mismatch")
        document = DesignDocument.model_validate(
            document.model_dump(mode="json") | {"asset_refs": [product_ref.model_dump(mode="json")]}
        )
        branded = apply_brand_to_new_design(document, policy)
        roles = {node.role for node in branded.nodes}
        price_node = next(node for node in branded.nodes if node.role == "price")
        product_node = next(node for node in branded.nodes if node.role == "product")
        required = {"title", "price", "product", "cta"}
        result["baseline_slot_valid"] = (
            required.issubset(roles)
            and branded.facts.price == case.price
            and price_node.plain_text == format_price_text(case.price, branded.facts.currency)
        )
        validate_brand_document(branded, kit=policy.kit, pin=policy.pin)
        result["baseline_brand_compliance"] = True
        result["baseline_text_overflow"] = _baseline_text_overflow(branded, profile)
        svg = render_svg(branded, assets={case.product_asset_id: case.product_bytes})
        result["baseline_protected_invariants"] = (
            branded.facts.price == case.price
            and product_node.asset_id == case.product_asset_id
            and _embedded_product_matches(svg, case.product_bytes)
        )
        if rasterizer is None:
            result["baseline_render_ok"] = bool(svg)
        else:
            artifact = rasterizer(svg)
            png = getattr(artifact, "png", None)
            png_sha256 = getattr(artifact, "png_sha256", None)
            width = getattr(artifact, "width", None)
            height = getattr(artifact, "height", None)
            result["baseline_render_ok"] = (
                type(png) is bytes
                and bool(png)
                and hashlib.sha256(png).hexdigest() == png_sha256
                and (width, height) == (branded.page.width, branded.page.height)
            )
            result["baseline_png_sha256"] = png_sha256
            result["baseline_rasterizer"] = getattr(artifact, "rasterizer", "unknown")
    except Exception as exc:
        result["baseline_error"] = type(exc).__name__
    result["baseline_latency_ms"] = round((time.perf_counter() - started) * 1000, 3)
    return result


def _run_candidate(
    case: SyntheticCase,
    profile: FontProfile,
    policy: BrandPolicy,
    catalog: Catalog,
) -> dict:
    started = time.perf_counter()
    result = {
        "candidate_slot_valid": False,
        "candidate_text_overflow": None,
        "candidate_brand_compliance": False,
        "candidate_protected_invariants": False,
        "candidate_render_ok": False,
        "candidate_png_sha256": None,
        "candidate_error": None,
    }
    try:
        inputs = TemplateInputs(
            title=case.title,
            price=case.price,
            product_asset_id=case.product_asset_id,
            product_digest=case.product_sha256,
            cta=case.cta,
        )
        bound = bind_slots(catalog, case.template_pin, inputs, case.product_bytes)
        bound_roles = {slot.geometry.role for slot in bound.slots}
        result["candidate_slot_valid"] = {"title", "price", "product", "cta"}.issubset(bound_roles)
        composite = compose_branded_template_png(
            catalog,
            case.template_pin,
            inputs,
            case.product_bytes,
            profile,
            kit=policy.kit,
            brand_pin=policy.pin,
        )
        with Image.open(BytesIO(composite.poster.png)) as bitmap:
            bitmap.load()
            record = catalog.resolve(case.template_pin)
            dimensions_ok = bitmap.size == (record.width, record.height)
            background_ok = bitmap.getpixel((0, 0)) == ImageColor.getcolor(
                policy.kit.palette.background, "RGBA"
            )
            x, y, width, height = composite.poster.product_box
            product_pixel = bitmap.getpixel((x + width // 2, y + height // 2))
            expected_product = (*ImageColor.getrgb(case.product_color), 255)
            product_pixels_ok = product_pixel == expected_product
            result["candidate_render_ok"] = (
                dimensions_ok
                and background_ok
                and product_pixels_ok
                and hashlib.sha256(composite.poster.png).hexdigest() == composite.poster.png_sha256
            )
        result["candidate_text_overflow"] = False
        result["candidate_brand_compliance"] = (
            composite.brand == policy.pin
            and composite.font_fingerprint == profile.fingerprint
            and background_ok
        )
        result["candidate_protected_invariants"] = (
            composite.poster.asset_sha256 == case.product_sha256
            and composite.poster.document_id == document_identity(case.template_pin, inputs)
            and product_pixels_ok
            and inputs.price == case.price
        )
        result["candidate_png_sha256"] = composite.poster.png_sha256
    except Exception as exc:
        result["candidate_error"] = type(exc).__name__
    result["candidate_latency_ms"] = round((time.perf_counter() - started) * 1000, 3)
    return result


def _percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(quantile * len(ordered)) - 1)
    return round(ordered[index], 3)


def _rate(passed: int, total: int) -> float | None:
    return round(passed / total, 4) if total else None


def _pipeline_summary(rows: list[dict], prefix: str, timing_scope: str) -> dict:
    total = len(rows)
    latencies = [
        row[f"{prefix}_latency_ms"]
        for row in rows
        if isinstance(row.get(f"{prefix}_latency_ms"), (int, float))
    ]
    overflow_values = [row[f"{prefix}_text_overflow"] for row in rows]
    checked_overflow = [value for value in overflow_values if value is not None]
    rasterizers = sorted(
        {
            row["baseline_rasterizer"]
            for row in rows
            if prefix == "baseline" and row.get("baseline_rasterizer")
        }
    )
    return {
        "slot_validity": {
            "passed": sum(row[f"{prefix}_slot_valid"] is True for row in rows),
            "total": total,
            "rate": _rate(sum(row[f"{prefix}_slot_valid"] is True for row in rows), total),
        },
        "text_overflow": {
            "overflow_cases": sum(value is True for value in checked_overflow),
            "checked_cases": len(checked_overflow),
            "unverified_cases": len(overflow_values) - len(checked_overflow),
            "rate": _rate(sum(value is True for value in checked_overflow), len(checked_overflow)),
        },
        "brand_compliance": {
            "passed": sum(row[f"{prefix}_brand_compliance"] is True for row in rows),
            "total": total,
            "rate": _rate(sum(row[f"{prefix}_brand_compliance"] is True for row in rows), total),
        },
        "protected_invariants": {
            "passed": sum(row[f"{prefix}_protected_invariants"] is True for row in rows),
            "total": total,
            "rate": _rate(
                sum(row[f"{prefix}_protected_invariants"] is True for row in rows), total
            ),
        },
        "render": {
            "successes": sum(row[f"{prefix}_render_ok"] is True for row in rows),
            "total": total,
            "rate": _rate(sum(row[f"{prefix}_render_ok"] is True for row in rows), total),
            "png_count": sum(bool(row.get(f"{prefix}_png_sha256")) for row in rows),
            "latency_ms": {
                "p50": _percentile(latencies, 0.50),
                "p95": _percentile(latencies, 0.95),
            },
            "timing_scope": timing_scope,
            "rasterizers": rasterizers,
        },
    }


def run_benchmark(
    profile: FontProfile,
    policy: BrandPolicy,
    *,
    cases: tuple[SyntheticCase, ...] | None = None,
    dataset: str = "regression",
    rasterizer: Callable[[str], object] | None = None,
) -> dict:
    """Run paired legacy and six-template cases with one pinned local font/brand."""
    if type(profile) is not FontProfile or type(policy) is not BrandPolicy:
        raise TypeError("a trusted FontProfile and BrandPolicy are required")
    if profile.family != policy.kit.font_family or profile.weight not in policy.kit.font_weights:
        raise ValueError("font profile does not satisfy the selected Brand Kit")
    if dataset not in {"regression", "challenge"}:
        raise ValueError("unknown benchmark dataset")
    if dataset == "challenge" and cases is not None:
        raise ValueError("challenge dataset is frozen")
    selected = (
        build_challenge_cases()
        if dataset == "challenge"
        else (build_cases() if cases is None else cases)
    )
    if len(selected) != 60 or len({case.brief_id for case in selected}) != 30:
        raise ValueError("benchmark requires exactly 30 briefs and two variants each")
    if len({case.case_id for case in selected}) != len(selected):
        raise ValueError("benchmark requires unique case IDs")
    variants = Counter(case.variant for case in selected)
    if variants != Counter({"A": 30, "B": 30}):
        raise ValueError("benchmark requires exactly 30 A and 30 B variants")
    paired = Counter((case.brief_id, case.variant) for case in selected)
    if any(count != 1 for count in paired.values()):
        raise ValueError("each brief requires one A and one B variant")

    catalog = builtin_catalog()
    expected_distribution = Counter({pin.template_id: 10 for pin in catalog.bindings()})
    distribution = Counter(case.template_pin.template_id for case in selected)
    if distribution != expected_distribution:
        raise ValueError("benchmark requires exactly 10 cases per template")
    for case in selected:
        catalog.resolve(case.template_pin)
    rows = []
    for case in selected:
        baseline = _run_baseline(case, profile, policy, rasterizer)
        candidate = _run_candidate(case, profile, policy, catalog)
        rows.append(
            {
                "case_id": case.case_id,
                "brief_id": case.brief_id,
                "variant": case.variant,
                "candidate_template_id": case.template_pin.template_id,
                "candidate_width": catalog.resolve(case.template_pin).width,
                "candidate_height": catalog.resolve(case.template_pin).height,
                **baseline,
                **candidate,
                **case_findings(baseline | candidate),
                **(
                    {"challenge_cohort": case.brief_id.split("-")[1]}
                    if dataset == "challenge"
                    else {}
                ),
            }
        )

    distribution = Counter(row["candidate_template_id"] for row in rows)
    baseline_scope = "svg_plus_png_rasterization" if rasterizer else "svg_generation_only"
    return {
        "schema_version": "1.0",
        "dataset_id": CHALLENGE_DATASET_ID if dataset == "challenge" else DATASET_ID,
        "dataset_kind": "synthetic_only",
        "dataset_sha256": _dataset_digest(selected),
        "case_count": len(selected),
        "unique_briefs": len({case.brief_id for case in selected}),
        "variants_per_brief": 2,
        "candidate_template_distribution": dict(sorted(distribution.items())),
        "baseline_template_id": "square-promo-v1",
        "brand_binding": policy.pin.model_dump(mode="json"),
        "font_profile": {
            "family": profile.family,
            "weight": profile.weight,
            "sha256": profile.sha256,
            "fingerprint": profile.fingerprint,
        },
        "model_calls": 0,
        "measurement_limits": {
            "manual_correction_steps": None,
            "real_ocr_accuracy": None,
            "real_vlm_quality": None,
            "production_latency": None,
            "note": (
                "Human correction and real OCR/VLM quality require separate human-labelled "
                "or model-attested cohorts; this offline synthetic benchmark cannot measure them."
            ),
        },
        "pipelines": {
            "fixed_template_baseline": _pipeline_summary(rows, "baseline", baseline_scope),
            "template_brand_candidate": _pipeline_summary(
                rows, "candidate", "pillow_png_composition"
            ),
        },
        "paired_analysis": paired_analysis(rows, comparable_render=rasterizer is not None),
        **(
            {
                "challenge_cohorts": {
                    cohort: paired_analysis(
                        [row for row in rows if row["challenge_cohort"] == cohort],
                        comparable_render=rasterizer is not None,
                    )["overall"]
                    for cohort in sorted({row["challenge_cohort"] for row in rows})
                }
            }
            if dataset == "challenge"
            else {}
        ),
        "warnings": [
            "Synthetic briefs and generated product PNGs only; no customer data.",
            "No OCR/VLM inference or model calls were made.",
            "Baseline SVG/CairoSVG and candidate Pillow renderers are different implementations.",
            "P50/P95 are local CPU wall-clock measurements, not production latency.",
            "Manual correction steps are intentionally unmeasured, not assumed to be zero.",
        ],
        "rows": rows,
    }


def write_report(report: dict, output_dir: Path) -> tuple[Path, Path]:
    """Write a summary JSON and per-case CSV without modifying source fixtures."""
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "template_brand_benchmark_summary.json"
    cases_path = output_dir / "template_brand_benchmark_cases.csv"
    summary = {key: value for key, value in report.items() if key != "rows"}
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    rows = report["rows"]
    if not rows:
        raise ValueError("benchmark report contains no case rows")
    with cases_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return summary_path, cases_path
