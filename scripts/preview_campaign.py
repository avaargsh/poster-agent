"""Inspect a local CampaignPlan v1 without rendering or recording a decision."""

from __future__ import annotations

import argparse
import json
import os
import stat
from pathlib import Path

from pydantic import ValidationError

from app.campaigns.brief_preflight import (
    CampaignBriefPreflightError,
    check_campaign_brief_preflight,
)
from app.campaigns.models import CampaignPlan, product_scene_projection

MAX_PLAN_BYTES = 64 * 1024
MAX_PRODUCT_BYTES = 10 * 1024 * 1024


def _read_local(path: Path, maximum: int, name: str) -> bytes:
    # O_NONBLOCK prevents a mistaken FIFO input from hanging before fstat.
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
                raise CampaignBriefPreflightError(f"{name} must be a nonempty bounded file")
            data = handle.read(maximum + 1)
    except OSError as exc:
        raise CampaignBriefPreflightError(f"cannot read {name}") from exc
    if not 0 < len(data) <= maximum:
        raise CampaignBriefPreflightError(f"{name} must be a nonempty bounded file")
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--product", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        try:
            plan = CampaignPlan.model_validate_json(_read_local(args.plan, MAX_PLAN_BYTES, "plan"))
        except ValidationError:
            parser.exit(2, "Campaign preview refused: invalid CampaignPlan v1 JSON\n")
        asset = _read_local(args.product, MAX_PRODUCT_BYTES, "product")
        checkpoint = Path(os.getenv("POSTER_CHECKPOINT_DB", "data/checkpoints.sqlite3"))
        if not checkpoint.is_file():
            raise CampaignBriefPreflightError("existing Brief checkpoint required")
        check_campaign_brief_preflight(plan, original_product_bytes=asset)
    except CampaignBriefPreflightError as exc:
        parser.exit(2, f"Campaign preview refused: {exc}\n")

    preview = {
        "schema": "campaign-draft-preview-1",
        "campaign_id": plan.campaign_id,
        "status": "DRAFT",
        "release_ready": False,
        "plan_fingerprint": plan.fingerprint(),
        "style_fingerprint": plan.style_fingerprint(),
        "asset_provenance_verified": False,
        "marketing_copy_reviewed": False,
        "scenes": [
            {**product_scene_projection(plan, scene.scene_id), "purpose": scene.purpose}
            for scene in plan.scenes
        ],
    }
    print(json.dumps(preview, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
