"""Internal channel candidates, not official specifications or export authority."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal
from math import gcd

from .template_identity import TemplateInputs


@dataclass(frozen=True)
class ChannelProfile:
    profile_id: str
    version: int
    channel: str
    ratio: tuple[int, int]
    width: int
    height: int
    inset: int
    title_limit: int
    cta_limit: int
    asset_type: str = "product-poster"
    status: str = "candidate"

    def __post_init__(self) -> None:
        if (
            type(self.profile_id) is not str
            or not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", self.profile_id)
            or self.channel not in {"generic", "taobao", "xiaohongshu", "douyin", "jd", "wechat"}
            or self.status != "candidate"
            or self.asset_type != "product-poster"
            or any(
                type(n) is not int
                for n in (
                    self.version,
                    self.width,
                    self.height,
                    self.inset,
                    self.title_limit,
                    self.cta_limit,
                )
            )
            or not 1 <= self.version
            or not (64 <= self.width <= 4096 and 64 <= self.height <= 4096)
            or not 0 <= 2 * self.inset < min(self.width, self.height)
            or not (1 <= self.title_limit <= 256 and 1 <= self.cta_limit <= 64)
        ):
            raise ValueError("invalid channel candidate")
        divisor = gcd(self.width, self.height)
        if (
            type(self.ratio) is not tuple
            or any(type(n) is not int for n in self.ratio)
            or self.ratio != (self.width // divisor, self.height // divisor)
        ):
            raise ValueError("ratio does not match canvas")

    @property
    def safe_area(self) -> tuple[int, int, int, int]:
        return (self.inset, self.inset, self.width - 2 * self.inset, self.height - 2 * self.inset)

    @property
    def digest(self) -> str:
        payload = {"schema": "poster-channel-profile/candidate-1", "profile": asdict(self)}
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# Internal design defaults only: no platform specification or compliance claim.
CHANNEL_PROFILES = (
    ChannelProfile("generic-square", 1, "generic", (1, 1), 1080, 1080, 54, 40, 12),
    ChannelProfile("generic-three-four", 1, "generic", (3, 4), 1080, 1440, 54, 40, 12),
    ChannelProfile("generic-four-five", 1, "generic", (4, 5), 1080, 1350, 54, 40, 12),
    ChannelProfile("generic-vertical", 1, "generic", (9, 16), 1080, 1920, 54, 40, 12),
    ChannelProfile("generic-wide", 1, "generic", (16, 9), 1920, 1080, 54, 40, 12),
    ChannelProfile("taobao-square", 1, "taobao", (1, 1), 1080, 1080, 54, 40, 12),
    ChannelProfile("xiaohongshu-portrait", 1, "xiaohongshu", (3, 4), 1080, 1440, 54, 40, 12),
    ChannelProfile("douyin-vertical", 1, "douyin", (9, 16), 1080, 1920, 54, 40, 12),
    ChannelProfile("jd-square", 1, "jd", (1, 1), 1080, 1080, 54, 40, 12),
    ChannelProfile("wechat-wide", 1, "wechat", (16, 9), 1920, 1080, 54, 40, 12),
)


def resolve_profile(profile_id: str, version: int, digest: str) -> ChannelProfile:
    """Resolve a trusted exact pin; never treat a client profile as authority."""
    if type(profile_id) is not str or type(version) is not int or type(digest) is not str:
        raise ValueError("invalid profile pin")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("invalid profile digest")
    for profile in CHANNEL_PROFILES:
        if profile.profile_id == profile_id and profile.version == version:
            if hmac.compare_digest(profile.digest, digest):
                return profile
            break
    raise ValueError("unknown or changed profile pin")


def prepare_channel_inputs(
    profile_id: str,
    version: int,
    digest: str,
    *,
    title: str,
    price: Decimal,
    product_asset_id: str,
    product_digest: str,
    cta: str | None = None,
) -> TemplateInputs:
    """Intersect pinned channel copy limits with existing template fact validation.

    This only prepares inputs; it does not render, approve or authorize delivery.
    Never truncate copy or modify protected business facts to fit a channel.
    """
    profile = resolve_profile(profile_id, version, digest)
    inputs = TemplateInputs(title, price, product_asset_id, product_digest, cta)
    if len(inputs.title) > profile.title_limit:
        raise ValueError("channel title limit exceeded")
    if inputs.cta is not None and len(inputs.cta) > profile.cta_limit:
        raise ValueError("channel CTA limit exceeded")
    return inputs
