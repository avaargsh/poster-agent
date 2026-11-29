"""Explicit local model candidate/critique CLI; never updates the poster library."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

from app.candidate_recheck import recheck_candidate
from app.designs.vlm_local import _SYSTEM_PROMPT, parse_findings
from app.local_model_provider import (
    EDIT_BASE,
    MAX_INPUT_BYTES,
    VISION_BASE,
    ModelCallError,
    edit_image,
    inspect_image,
    local_client,
    verify_model,
)
from app.mask_composite import MAX_MASK_BYTES
from app.masked_repair import execute_masked_repair


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    edit = commands.add_parser("edit")
    edit.add_argument("source", type=Path)
    edit.add_argument("--prompt", required=True)
    edit.add_argument("--output", type=Path, required=True)
    edit.add_argument("--mask", type=Path, help="binary PNG; white editable, black protected")
    edit.add_argument("--size", choices=["512x512", "1024x1024"], default="1024x1024")
    critique = commands.add_parser("critique")
    critique.add_argument("source", type=Path)
    recheck = commands.add_parser("recheck", help="offline pixel comparison; no inference")
    recheck.add_argument("source", type=Path)
    recheck.add_argument("--candidate", type=Path, required=True)
    recheck.add_argument("--mask", type=Path, required=True)
    for command in (edit, critique):
        command.add_argument("--apply", action="store_true", help="explicitly run local inference")
    args = parser.parse_args()
    if args.command != "recheck" and not args.apply:
        parser.error("explicit --apply is required to run inference")
    try:
        with args.source.open("rb") as stream:
            source = stream.read(MAX_INPUT_BYTES + 1)
        if not 0 < len(source) <= MAX_INPUT_BYTES:
            raise ModelCallError("input image exceeds limit or is empty")
        if args.command == "recheck":
            with args.candidate.open("rb") as stream:
                candidate = stream.read(MAX_INPUT_BYTES + 1)
            with args.mask.open("rb") as stream:
                mask_blob = stream.read(MAX_MASK_BYTES + 1)
            result = recheck_candidate(source, candidate, mask_blob)
            print(json.dumps(result, ensure_ascii=False))
            return int(result["status"] != "MASK_PRESERVED")
        if args.command == "edit" and (
            args.output.suffix.lower() != ".png" or args.output.exists() or args.output.is_symlink()
        ):
            raise ModelCallError("output must be a new PNG file")
        mask_blob = None
        if args.command == "edit" and args.mask is not None:
            with args.mask.open("rb") as stream:
                mask_blob = stream.read(MAX_MASK_BYTES + 1)
        with local_client() as client:
            if args.command == "edit":
                model = os.getenv("OMNI_EDIT_MODEL", "Qwen/Qwen-Image-Edit-2511")
                if mask_blob is not None:
                    repair = execute_masked_repair(
                        client, model, source, mask_blob, args.prompt, size=args.size
                    )
                    image = repair.image
                else:
                    verify_model(client, EDIT_BASE, model)
                    image = edit_image(client, model, source, args.prompt, size=args.size)
                # Never overwrite source, existing candidates, or library assets.
                with args.output.open("xb") as stream:
                    image.save(stream, format="PNG")
                result = {"candidate": str(args.output), "status": "CANDIDATE_CREATED"}
                if mask_blob is not None:
                    result["mask_sha256"] = repair.mask_sha256
                    result["editable_pixels"] = repair.editable_pixels
                    result["outside_mask_preserved"] = True
            else:
                model = os.getenv("VISION_MODEL", "Qwen/Qwen2.5-VL-7B-Instruct")
                verify_model(client, VISION_BASE, model)
                reply = inspect_image(
                    client,
                    model,
                    source,
                    "Review only soft visual composition issues.",
                    system_prompt=_SYSTEM_PROMPT,
                )
                result = {"findings": parse_findings(reply), "status": "DECLARED_FINDINGS"}
        result.update(
            {
                "model": model,
                "source_sha256": hashlib.sha256(source).hexdigest(),
                "quality_verified": False,
                "model_execution_attested": False,
                "repair_authorized": False,
                "release_ready": False,
            }
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ModelCallError, OSError, ValueError) as exc:
        print(json.dumps({"status": "FAILED", "reason": type(exc).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
