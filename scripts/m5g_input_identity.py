"""Snapshot and compare M5g source identities without rendering or model calls."""

from __future__ import annotations

import csv
import io
from pathlib import Path

MAX_MANIFEST_BYTES = 2 * 1024 * 1024

# The prepared request digest is path-independent. Compare file digests too
# for explicit source-drift diagnostics; don't compare the path-scoped
# idempotency key, since a private evidence bundle may be relocated.
_INPUT_FIELDS = (
    ("product_sha256", "product_sha256"),
    ("logo_sha256", "logo_sha256"),
    ("cutout_sha256", "product_cutout_sha256"),
    ("request_sha256", "request_sha256"),
)


def read_manifest_snapshot(path: Path) -> tuple[bytes, list[str] | None, list[dict]]:
    """Hash and parse one bounded UTF-8 CSV byte snapshot."""
    with path.open("rb") as stream:
        raw = stream.read(MAX_MANIFEST_BYTES + 1)
    if not raw or len(raw) > MAX_MANIFEST_BYTES:
        raise ValueError("CSV 清单为空或超过 2 MiB")
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        columns = reader.fieldnames
        records = list(reader)
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError("CSV 清单不是合法 UTF-8 CSV") from exc
    if any(None in row or any(value is None for value in row.values()) for row in records):
        raise ValueError("CSV 行列数与表头不一致")
    return raw, columns, records


def mismatched_inputs(prepared: dict, recorded: dict) -> tuple[str, ...]:
    """Return recorded source/request fields that differ from fresh preflight.

    Older records may omit an unused optional logo or cutout; missing required
    product/request hashes never match the preflight's validated values.
    """
    return tuple(
        recorded_field
        for prepared_field, recorded_field in _INPUT_FIELDS
        if prepared[prepared_field] != recorded.get(recorded_field)
    )
