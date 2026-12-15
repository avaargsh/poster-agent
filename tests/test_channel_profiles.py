from dataclasses import FrozenInstanceError, replace

import pytest

from app.designs.channel_profiles import CHANNEL_PROFILES, ChannelProfile, resolve_profile


def test_generic_ratios_and_candidate_channels():
    assert {p.ratio for p in CHANNEL_PROFILES if p.channel == "generic"} == {
        (1, 1),
        (3, 4),
        (4, 5),
        (9, 16),
        (16, 9),
    }
    assert {p.channel for p in CHANNEL_PROFILES} == {
        "generic",
        "taobao",
        "xiaohongshu",
        "douyin",
        "jd",
        "wechat",
    }
    assert all(p.status == "candidate" for p in CHANNEL_PROFILES)


def test_exact_version_and_digest_required():
    profile = CHANNEL_PROFILES[0]
    assert resolve_profile(profile.profile_id, profile.version, profile.digest) == profile
    with pytest.raises(ValueError):
        resolve_profile(profile.profile_id, profile.version + 1, profile.digest)
    with pytest.raises(ValueError):
        resolve_profile(profile.profile_id, profile.version, "0" * 64)
    assert replace(profile, title_limit=profile.title_limit + 1).digest != profile.digest
    with pytest.raises(FrozenInstanceError):
        profile.version = 2


@pytest.mark.parametrize(
    "changes",
    [
        {"width": True},
        {"height": 0},
        {"inset": 600},
        {"title_limit": 0},
        {"version": True},
        {"status": "official"},
        {"ratio": (2, 2)},
    ],
)
def test_invalid_profile_rejected(changes):
    with pytest.raises(ValueError):
        replace(CHANNEL_PROFILES[0], **changes)


def test_safe_area():
    profile = ChannelProfile("example", 1, "generic", (1, 1), 1080, 1080, 54, 40, 12)
    assert profile.safe_area == (54, 54, 972, 972)
