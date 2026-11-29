"""Strict GPU inventory and optional operator-defined free-memory thresholds."""

from __future__ import annotations

import re

THRESHOLDS = {
    "image-generation": "POSTER_GENERATE_MIN_FREE_MIB",
    "image-edit": "POSTER_EDIT_MIN_FREE_MIB",
    "vision": "POSTER_VISION_MIN_FREE_MIB",
}


class CapacityError(ValueError):
    pass


def parse_inventory(listing: str) -> tuple[dict, dict]:
    aliases = {}
    memory = {}
    for line in listing.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) != 4:
            raise CapacityError("invalid NVIDIA GPU inventory")
        index, uuid, total, free = parts
        if (
            not re.fullmatch(r"[0-9]+", index)
            or not re.fullmatch(r"GPU-[a-zA-Z0-9-]+", uuid)
            or not re.fullmatch(r"[0-9]+", total)
            or not re.fullmatch(r"[0-9]+", free)
            or index in aliases
            or uuid in aliases
        ):
            raise CapacityError("invalid or duplicate NVIDIA GPU inventory")
        total_mib, free_mib = int(total), int(free)
        if total_mib <= 0 or not 0 <= free_mib <= total_mib:
            raise CapacityError("invalid NVIDIA GPU memory values")
        aliases.update({index: uuid, uuid: uuid})
        memory[uuid] = {"total_mib": total_mib, "free_mib": free_mib}
    if not memory:
        raise CapacityError("no NVIDIA GPU inventory")
    return aliases, memory


def assess_capacity(allocations: dict, memory: dict, env: dict) -> dict:
    """A measured free-memory floor is not a prediction of model memory fit."""
    report = {}
    for service, uuid in allocations.items():
        key = THRESHOLDS[service]
        info = memory[uuid]
        value = env.get(key)
        minimum = None
        status = "NOT_CONFIGURED"
        if value is not None:
            if not re.fullmatch(r"[0-9]{1,9}", value) or int(value) <= 0:
                raise CapacityError(f"{key} must be a positive integer in MiB")
            minimum = int(value)
            if minimum > info["free_mib"]:
                raise CapacityError(
                    f"{service}: free GPU memory {info['free_mib']} MiB "
                    f"is below configured minimum {minimum} MiB"
                )
            status = "MINIMUM_MET"
        report[service] = {
            **info,
            "minimum_free_mib": minimum,
            "status": status,
        }
    return report
