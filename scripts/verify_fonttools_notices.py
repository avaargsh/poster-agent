"""Verify FontTools notices inside the actual installed CPU image."""

from __future__ import annotations

import hashlib
import json
import sys
from importlib.metadata import Distribution, PackageNotFoundError, distribution

VERSION = "4.69.1"
# Both Linux CPython 3.12 x86-64 and platform-independent wheels pinned in
# uv.lock carry these exact notices. Re-evaluate these pins on a version bump.
NOTICE_SHA256 = {
    "LICENSE": "6787208f83f659ccbc2223b2fde952ffa6f7e8aca62f1a8a2bf5bc51bb1b2383",
    "LICENSE.external": "94a83aaee0729a0f302d34acc4acecbd9d58366f262429075fe557e4a54b2e69",
}


class NoticeError(ValueError):
    """Required installed notice was missing or mismatched."""


def verify(dist: Distribution) -> dict[str, str | dict[str, str]]:
    if dist.version != VERSION:
        raise NoticeError(f"FontTools {VERSION} was not installed")
    if set(dist.metadata.get_all("License-File") or ()) != set(NOTICE_SHA256):
        raise NoticeError("unexpected FontTools License-File declarations")

    receipt = {}
    for name, expected in NOTICE_SHA256.items():
        target = (f"fonttools-{VERSION}.dist-info", "licenses", name)
        candidates = [item for item in (dist.files or ()) if item.parts == target]
        if len(candidates) != 1:
            raise NoticeError(f"missing or duplicate FontTools {name} in installed RECORD")
        path = dist.locate_file(candidates[0])
        try:
            with open(path, "rb") as handle:
                data = handle.read(1024 * 1024 + 1)
        except OSError:
            raise NoticeError(f"could not read installed FontTools {name}") from None
        if len(data) > 1024 * 1024 or hashlib.sha256(data).hexdigest() != expected:
            raise NoticeError(f"installed FontTools {name} does not match the pinned wheel")
        receipt[name] = expected
    return {"version": VERSION, "notices": receipt}


def main() -> int:
    try:
        receipt = verify(distribution("fonttools"))
    except (NoticeError, PackageNotFoundError) as exc:
        print(f"FontTools notice verification failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
