"""Opt-in local snapshot plan for Omni generation and editing."""

from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import dataclass

from scripts.data_backup import BackupError
from scripts.pinned_vision import PinnedVisionError, check_pin, validate_pin

CONFIG = {
    "generate": ("OMNI_GENERATION_MODEL", "Qwen/Qwen-Image", "POSTER_GENERATE"),
    "edit": ("OMNI_EDIT_MODEL", "Qwen/Qwen-Image-Edit-2511", "POSTER_EDIT"),
}


class OmniPinError(ValueError):
    pass


@dataclass(frozen=True)
class OmniPin:
    model: str
    revision: str
    path: str
    manifest: str | None


def resolve_pin(profile: str, env: dict) -> OmniPin | None:
    if profile not in CONFIG:
        raise OmniPinError("unsupported Omni profile")
    model_key, default, prefix = CONFIG[profile]
    revision = env.get(prefix + "_REVISION")
    manifest = env.get(prefix + "_MANIFEST_SHA256")
    if revision is None:
        if manifest is not None:
            raise OmniPinError("manifest requires explicit revision")
        return None
    model = env.get(model_key) or default
    try:
        validate_pin(model, revision)
    except PinnedVisionError as exc:
        raise OmniPinError(str(exc)) from exc
    if (
        "--" in model
        or ".." in model
        or any(part.endswith((".", "-")) for part in model.split("/"))
    ):
        raise OmniPinError("invalid repository identifier")
    if manifest is not None and not re.fullmatch(r"[0-9a-f]{64}", manifest):
        raise OmniPinError("manifest SHA must be a full lowercase SHA256 digest")
    directory = model.replace("/", "--")
    path = f"/root/.cache/huggingface/hub/models--{directory}/snapshots/{revision}"
    return OmniPin(model, revision, path, manifest)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=CONFIG)
    args = parser.parse_args()
    try:
        pin = resolve_pin(args.profile, dict(os.environ))
        if pin is None:
            raise OmniPinError("explicit revision required")
        receipt = check_pin(pin.model, pin.revision, expected_manifest_sha256=pin.manifest)
        print(
            json.dumps(
                {
                    **receipt,
                    "status": "PINNED_OMNI_PREFLIGHT_OK",
                    "profile": args.profile,
                    "snapshot_path": pin.path,
                }
            )
        )
        return 0
    except (OmniPinError, PinnedVisionError, BackupError, OSError) as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
