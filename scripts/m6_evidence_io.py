"""Bounded, strict metadata snapshots for local M6 evidence."""

from __future__ import annotations

import csv
import hashlib
import io
from pathlib import Path

from app.strict_json import loads_strict_json


class M6ValidationError(ValueError):
    """A local evidence package cannot be validated safely."""


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


MAX_METADATA_BYTES = 2_000_000


def _read_snapshot(path: Path, label: str) -> tuple[Path, bytes]:
    """Read at most the declared limit plus one byte from a local regular file."""
    path = path.resolve(strict=True)
    if not path.is_file():
        raise M6ValidationError(f"{label} 必须是普通文件")
    with path.open("rb") as stream:
        raw = stream.read(MAX_METADATA_BYTES + 1)
    if not raw or len(raw) > MAX_METADATA_BYTES:
        raise M6ValidationError(f"{label} 为空或超过 2 MB")
    return path, raw


def _read_csv(path: Path, fields: tuple[str, ...], label: str):
    path, raw = _read_snapshot(path, f"{label} CSV")
    try:
        # One bounded byte snapshot serves both the digest and the parser.
        # Reopening path here could parse a different CSV than the hashed one.
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        header = reader.fieldnames
        if not header or len(header) != len(set(header)) or set(header) != set(fields):
            raise M6ValidationError(
                f"{label} CSV 表头不匹配；缺失列={sorted(set(fields) - set(header or []))}，"
                f"额外列={sorted(set(header or []) - set(fields))}"
            )
        rows = []
        for line, row in enumerate(reader, start=2):
            if None in row or any(value is None for value in row.values()):
                raise M6ValidationError(f"{label} CSV 第 {line} 行列数与表头不一致")
            rows.append({key: (value or "").strip() for key, value in row.items()})
    except (UnicodeDecodeError, csv.Error) as exc:
        raise M6ValidationError(f"{label} CSV 不是合法 UTF-8 CSV") from exc
    if not rows:
        raise M6ValidationError(f"{label} CSV 没有数据行")
    return path, rows, _sha(raw)


def _read_json(path: Path, label: str) -> tuple[Path, dict, str]:
    path, raw = _read_snapshot(path, f"{label} JSON")
    try:
        value = loads_strict_json(raw)
    except (UnicodeDecodeError, ValueError) as exc:
        raise M6ValidationError(f"{label} 不是严格合法 UTF-8 JSON：{exc}") from exc
    if not isinstance(value, dict):
        raise M6ValidationError(f"{label} 顶层必须是 JSON object")
    return path, value, _sha(raw)
