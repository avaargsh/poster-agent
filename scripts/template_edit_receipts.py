"""Verify local receipt bytes and task metadata, not human authorship or quality."""

from __future__ import annotations

import hashlib
import io
import json
import re
from pathlib import Path

MAX_RECEIPT_BYTES = 32 * 1024 * 1024
MAX_TRACE_BYTES = 1024 * 1024
MAX_PNG_PIXELS = 16 * 1024 * 1024


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate trace JSON field")
        result[key] = value
    return result


def _read_receipt(directory: Path, name: str, expected: str, limit: int) -> bytes:
    path = directory / name
    if path.is_symlink():
        raise ValueError("receipt symlink refused")
    if not path.is_file():
        raise ValueError(f"missing regular receipt: {name}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError(f"empty or oversized receipt: {name}")
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"receipt digest mismatch: {name}")
    return data


def _verify_static_png(data: bytes, name: str) -> None:
    """Check PNG structure and full pixel decoding within a bounded image size."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
            if (
                image.width < 1
                or image.height < 1
                or image.width * image.height > MAX_PNG_PIXELS
                or getattr(image, "n_frames", 1) != 1
            ):
                raise ValueError(f"oversized or animated PNG receipt: {name}")
            image.verify()
        with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
            image.load()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError(f"invalid PNG receipt: {name}") from exc


def verify_task_receipts(
    root: Path, row: dict[str, str], *, expected_start_png_sha256: str | None = None
) -> None:
    """Verify a validated attempted row in a private, quiescent evidence directory.

    Optionally require the standardized starting render to match the committed
    display PNG and decode both the starting and any recorded final PNG.
    """
    if row["outcome"] not in {"COMPLETED", "FAILED"}:
        raise ValueError("receipt verification requires an attempted task")
    if row["side"] not in {"A", "B"}:
        raise ValueError("invalid task side")
    if root.is_symlink() or not root.is_dir():
        raise ValueError("evidence root must be a real directory")
    directory = root.resolve(strict=True)
    for part in (row["operator_id"], row["case_id"], row["side"]):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", part):
            raise ValueError("invalid receipt directory component")
        directory = directory / part
        if directory.is_symlink():
            raise ValueError("receipt directory symlink refused")
        if not directory.is_dir():
            raise ValueError("missing receipt directory")
    _read_receipt(directory, "start.json", row["start_snapshot_sha256"], MAX_RECEIPT_BYTES)
    if expected_start_png_sha256 is not None:
        start = _read_receipt(directory, "start.png", expected_start_png_sha256, MAX_RECEIPT_BYTES)
        _verify_static_png(start, "start.png")
    if row["final_png_sha256"] or row["outcome"] == "COMPLETED":
        final = _read_receipt(directory, "final.png", row["final_png_sha256"], MAX_RECEIPT_BYTES)
        if expected_start_png_sha256 is not None:
            _verify_static_png(final, "final.png")
    raw = _read_receipt(directory, "trace.json", row["task_trace_sha256"], MAX_TRACE_BYTES)
    trace = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    expected = {key: value for key, value in row.items() if key != "task_trace_sha256"}
    if (
        not isinstance(trace, dict)
        or type(trace.get("schema_version")) is not int
        or trace["schema_version"] != 1
        or trace.get("task") != expected
    ):
        raise ValueError("trace task mismatch")
