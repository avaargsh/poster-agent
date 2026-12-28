"""Read-only, operator-owned Brand Kit registry for one local service lifespan.

A requested pin is a selector, never proof of authority. Only entries loaded
from the configured manifest can initiate a brand-bound design.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from .brand_kit import decode_brand_json
from .errors import DesignError, InvalidCommandError
from .models import BrandKitBinding, BrandPolicy

MAX_BRAND_REGISTRY_BYTES = 256 * 1024
MAX_BRAND_REGISTRY_ENTRIES = 64


class BrandRegistryUnavailable(DesignError):
    code = "BRAND_REGISTRY_UNAVAILABLE"

    @property
    def default_message(self) -> str:
        return "brand registry is unavailable"


@dataclass(frozen=True)
class BrandRegistry:
    """Validated, deeply frozen entries sorted by brand ID and version."""

    entries: tuple[BrandPolicy, ...] = ()

    def __post_init__(self) -> None:
        if len(self.entries) > MAX_BRAND_REGISTRY_ENTRIES:
            raise ValueError("too many Brand Kit entries")
        checked = tuple(
            BrandPolicy.model_validate(policy.model_dump(mode="python")) for policy in self.entries
        )
        keys = [(policy.pin.brand_id, policy.pin.version) for policy in checked]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate Brand Kit identity and version")
        object.__setattr__(
            self, "entries", tuple(sorted(checked, key=lambda p: (p.pin.brand_id, p.pin.version)))
        )

    def resolve(self, selector: BrandKitBinding) -> BrandPolicy:
        if not isinstance(selector, BrandKitBinding):
            raise InvalidCommandError("invalid brand selection", code="BRAND_SELECTION_INVALID")
        try:
            pin = BrandKitBinding.model_validate(selector.model_dump(mode="python"))
        except ValueError:
            raise InvalidCommandError(
                "invalid brand selection", code="BRAND_SELECTION_INVALID"
            ) from None
        for policy in self.entries:
            if (policy.pin.brand_id, policy.pin.version) == (pin.brand_id, pin.version):
                if policy.pin != pin:
                    raise InvalidCommandError(
                        "brand selection digest does not match registered version",
                        code="BRAND_PIN_MISMATCH",
                    )
                return policy
        raise InvalidCommandError("brand version is not registered", code="BRAND_NOT_FOUND")


EMPTY_BRAND_REGISTRY = BrandRegistry()


def parse_brand_registry(raw: bytes) -> BrandRegistry:
    """Validate the whole manifest or reject it; no partial/fallback selection."""

    value = decode_brand_json(raw, max_bytes=MAX_BRAND_REGISTRY_BYTES)
    if (
        not isinstance(value, dict)
        or set(value) != {"schema_version", "entries"}
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or not isinstance(value["entries"], list)
        or len(value["entries"]) > MAX_BRAND_REGISTRY_ENTRIES
    ):
        raise ValueError("invalid Brand Kit registry")
    return BrandRegistry(tuple(BrandPolicy.model_validate(entry) for entry in value["entries"]))


def load_brand_registry(path: Path) -> BrandRegistry:
    """Read a bounded regular operator file, never a client-supplied path.

    Nonblocking open avoids waiting on FIFOs; reject symlinks and special
    files at the final component. The operator owns the parent directory.
    """

    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_BRAND_REGISTRY_BYTES:
                raise ValueError("invalid Brand Kit registry file")
            return parse_brand_registry(stream.read(MAX_BRAND_REGISTRY_BYTES + 1))
    except (OSError, ValueError, AttributeError):
        raise BrandRegistryUnavailable() from None
