"""Build a draft-only copy correction for one previously rejected scene.

The caller must load its prior outcome from trusted server-side evidence, not
client parameters. A matching plan checksum is not proof that a render ran,
or an approval, identity or authorization.
"""

from __future__ import annotations

import hmac
import re
from dataclasses import dataclass
from typing import Literal

from pydantic import ValidationError

from .brief_preflight import check_campaign_brief_preflight
from .models import CampaignPlan


class CampaignRetryScopeError(ValueError):
    """A proposed correction does not belong to the requested failed draft."""


@dataclass(frozen=True)
class PriorSceneOutcome:
    plan_fingerprint: str
    scene_id: str
    status: Literal["LAYOUT_REJECTED", "DRAFT_RENDERED"]


def prepare_copy_retry(
    previous: CampaignPlan,
    prior_outcome: PriorSceneOutcome,
    *,
    replacement_copy: str,
    original_product_bytes: bytes,
) -> CampaignPlan:
    """Return a new draft; never render, record an attempt, or grant a permit."""
    if not isinstance(previous, CampaignPlan) or not isinstance(prior_outcome, PriorSceneOutcome):
        raise CampaignRetryScopeError("validated plan and trusted prior outcome required")
    if prior_outcome.status != "LAYOUT_REJECTED":
        raise CampaignRetryScopeError("prior scene outcome is not a layout failure")
    fingerprint = prior_outcome.plan_fingerprint
    if (
        not isinstance(fingerprint, str)
        or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None
        or not hmac.compare_digest(previous.fingerprint(), fingerprint)
    ):
        raise CampaignRetryScopeError("prior plan fingerprint does not match")
    payload = previous.model_dump(mode="json")
    for item in payload["scenes"]:
        if item["scene_id"] == prior_outcome.scene_id:
            if not isinstance(replacement_copy, str) or replacement_copy == item["marketing_copy"]:
                raise CampaignRetryScopeError("retry requires different marketing copy")
            item["marketing_copy"] = replacement_copy
            break
    else:
        raise CampaignRetryScopeError("retry scene is absent from the prior plan")
    try:
        revised = CampaignPlan.model_validate(payload)
    except ValidationError as exc:
        raise CampaignRetryScopeError("invalid replacement marketing copy") from exc
    check_campaign_brief_preflight(revised, original_product_bytes=original_product_bytes)
    return revised
