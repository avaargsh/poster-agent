"""Operator-provided GPU capacity thresholds; no model-fit prediction."""

import pytest

from scripts.gpu_capacity import CapacityError, assess_capacity, parse_inventory


def test_inventory_normalizes_index_and_uuid():
    aliases, memory = parse_inventory("0, GPU-abc, 81920, 65000\n")
    assert aliases == {"0": "GPU-abc", "GPU-abc": "GPU-abc"}
    assert memory == {"GPU-abc": {"total_mib": 81920, "free_mib": 65000}}


@pytest.mark.parametrize(
    "listing",
    [
        "0, GPU-abc, 81920, N/A",
        "0, GPU-abc, 100, 101",
        "0, GPU-abc, 100, -1",
        "0, GPU-abc, 100, 20\n0, GPU-def, 100, 30",
        "0, GPU-abc, 100, 20\n1, GPU-abc, 100, 30",
        "",
    ],
)
def test_invalid_inventory_rejected(listing):
    with pytest.raises(CapacityError):
        parse_inventory(listing)


def test_unconfigured_threshold_is_advisory():
    report = assess_capacity(
        {"vision": "GPU-abc"}, {"GPU-abc": {"total_mib": 24000, "free_mib": 100}}, {}
    )
    assert report["vision"]["status"] == "NOT_CONFIGURED"
    assert report["vision"]["minimum_free_mib"] is None


def test_explicit_threshold_accepts_exact_boundary():
    report = assess_capacity(
        {"vision": "GPU-abc"},
        {"GPU-abc": {"total_mib": 24000, "free_mib": 16000}},
        {"POSTER_VISION_MIN_FREE_MIB": "16000"},
    )
    assert report["vision"]["status"] == "MINIMUM_MET"


@pytest.mark.parametrize("value", ["16001", "0", "-1", "bad", "1.5", "24001"])
def test_insufficient_or_invalid_threshold_blocks(value):
    with pytest.raises(CapacityError):
        assess_capacity(
            {"vision": "GPU-abc"},
            {"GPU-abc": {"total_mib": 24000, "free_mib": 16000}},
            {"POSTER_VISION_MIN_FREE_MIB": value},
        )
