"""Optional operator-pinned physical face for read-only branded previews."""

from __future__ import annotations

import logging
import os
import stat

from .font_profile import MAX_FONT_BYTES, FontProfile

logger = logging.getLogger(__name__)


def configured_preview_font() -> FontProfile | None:
    """Snapshot one local face for this lifespan. Invalid configuration fails closed."""

    prefix = "POSTER_TEMPLATE_PREVIEW_FONT_"
    values = {key: os.environ.get(prefix + key) for key in ("FILE", "SHA256", "INDEX", "WEIGHT")}
    if all(value is None for value in values.values()):
        return None
    try:
        path, digest, index, weight = (values[key] for key in ("FILE", "SHA256", "INDEX", "WEIGHT"))
        if not path or not digest or index is None or weight is None:
            raise ValueError("incomplete font pin")
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= MAX_FONT_BYTES:
                raise ValueError("invalid font file")
            raw = stream.read(MAX_FONT_BYTES + 1)
        return FontProfile(raw, digest, int(index), "Noto Sans CJK SC", int(weight))
    except (OSError, ValueError, AttributeError, OverflowError):
        logger.warning("branded template preview font unavailable")
        return None
