"""Frozen synthetic boundary inputs, separate from the regression dataset."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class ChallengeSpec:
    case_id: str
    brief_id: str
    variant: str
    cohort: str
    template_index: int
    title: str
    cta: str
    price: Decimal
    product_size: tuple[int, int]


def challenge_specs() -> tuple[ChallengeSpec, ...]:
    cohorts = ("long_cjk", "wide_latin", "mixed_copy", "price_cta", "asset_ratio")
    specs = []
    for cohort in cohorts:
        for template_index in range(6):
            brief_id = f"challenge-{cohort}-{template_index + 1:02d}"
            for variant in ("A", "B"):
                is_b = variant == "B"
                title = "新品立即选购"
                cta = "立即选购"
                price = Decimal("199.00")
                size = (48, 64)
                if cohort == "long_cjk":
                    title = "新品" * (17 if is_b else 15) + ("购" if is_b else "")
                elif cohort == "wide_latin":
                    title = "W" * (35 if is_b else 30)
                elif cohort == "mixed_copy":
                    title = "新品WWW" * (7 if is_b else 6)
                elif cohort == "price_cta":
                    price = Decimal("999999.00" if is_b else "0.01")
                    cta = "立即选购" * (3 if is_b else 2)
                else:
                    size = (24, 240) if is_b else (240, 24)
                specs.append(
                    ChallengeSpec(
                        f"{brief_id}-{variant}",
                        brief_id,
                        variant,
                        cohort,
                        template_index,
                        title,
                        cta,
                        price,
                        size,
                    )
                )
    return tuple(specs)
