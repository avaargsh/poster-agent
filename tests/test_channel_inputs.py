from decimal import Decimal

import pytest

from app.designs.channel_profiles import CHANNEL_PROFILES
from app.designs.template_identity import TemplateInputs


def prepare(profile, **changes):
    from app.designs.channel_profiles import prepare_channel_inputs

    values = {
        "title": "商品标题",
        "price": Decimal("19.90"),
        "product_asset_id": "sku_1",
        "product_digest": "a" * 64,
        "cta": "立即购买",
    }
    values.update(changes)
    return prepare_channel_inputs(profile.profile_id, profile.version, profile.digest, **values)


@pytest.mark.parametrize("profile", CHANNEL_PROFILES, ids=lambda p: p.profile_id)
def test_channel_uses_existing_template_facts(profile):
    result = prepare(profile, title="商" * 35, cta="购" * 12)
    assert result == TemplateInputs("商" * 35, Decimal("19.90"), "sku_1", "a" * 64, "购" * 12)


@pytest.mark.parametrize(
    "changes",
    [
        {"title": "商" * 36},
        {"cta": "购" * 13},
        {"title": "\n商品"},
        {"price": Decimal("19.999")},
        {"product_digest": "bad"},
    ],
)
def test_invalid_template_facts_rejected(changes):
    with pytest.raises(ValueError):
        prepare(CHANNEL_PROFILES[0], **changes)


def test_missing_optional_cta_is_not_invented():
    assert prepare(CHANNEL_PROFILES[0], cta=None).cta is None


def test_stale_profile_pin_rejected():
    from dataclasses import replace

    with pytest.raises(ValueError, match="unknown or changed profile pin"):
        prepare(replace(CHANNEL_PROFILES[0], title_limit=10))
