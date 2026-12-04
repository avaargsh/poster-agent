from collections import Counter

from evals.template_brand_challenge import challenge_specs


def test_challenge_is_balanced_and_deterministic():
    specs = challenge_specs()
    assert specs == challenge_specs()
    assert len(specs) == 60
    assert len({spec.case_id for spec in specs}) == 60
    assert Counter(spec.cohort for spec in specs) == {
        name: 12 for name in ("long_cjk", "wide_latin", "mixed_copy", "price_cta", "asset_ratio")
    }
    assert Counter(spec.template_index for spec in specs) == dict.fromkeys(range(6), 10)
    pairs = Counter((spec.brief_id, spec.variant) for spec in specs)
    assert len(pairs) == 60
    assert all(count == 1 for count in pairs.values())
    for brief in {spec.brief_id for spec in specs}:
        pair = [spec for spec in specs if spec.brief_id == brief]
        assert {spec.variant for spec in pair} == {"A", "B"}
        assert len({spec.template_index for spec in pair}) == 1


def test_challenge_respects_input_limits_and_exercises_boundaries():
    specs = challenge_specs()
    assert all(1 <= len(spec.title) <= 35 and 1 <= len(spec.cta) <= 12 for spec in specs)
    assert max(len(spec.title) for spec in specs) == 35
    assert max(len(spec.cta) for spec in specs) == 12
    assert {str(spec.price) for spec in specs} >= {"0.01", "999999.00"}
    assert {spec.product_size for spec in specs} >= {(240, 24), (24, 240)}
