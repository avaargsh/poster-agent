"""Operator-pinned local model bundles for opt-in DesignDocument OCR.

These digests verify files as seen by this local process, not independent model
authenticity or a guarantee of blocked network egress. Production must also
restrict outbound traffic and pin the PaddleOCR/PaddlePaddle packages.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

_MAX_ENTRIES = 256
_MAX_DIRECTORIES = 256
_MAX_TOTAL_BYTES = 4 * 1024**3
_MAX_FILE_BYTES = 2 * 1024**3
_MAX_DEPTH = 8
_SHA256_LENGTH = 64
_PROFILE_KEYS = {
    "schema_version",
    "text_detection_model_dir",
    "text_recognition_model_dir",
    "text_detection_sha256",
    "text_recognition_sha256",
}


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate model profile key")
        result[key] = value
    return result


def _reject_non_finite_json(value: str) -> None:
    raise ValueError("non-finite model profile value")


class OCRModelProfileError(RuntimeError):
    """Required model paths or their pinned file contents are unverifiable."""


@dataclass(frozen=True)
class LocalOCRModelProfile:
    detector_dir: str
    recognizer_dir: str
    fingerprint: str
    model_variant: str = "default"

    @property
    def engine_args(self) -> tuple[str, str, str] | tuple[str, str, str, str]:
        args = (self.detector_dir, self.recognizer_dir, self.fingerprint)
        return args if self.model_variant == "default" else (*args, self.model_variant)


def _file_identity(metadata: os.stat_result) -> tuple[int, int, int, int, int, int]:
    # Ignore atime: opening/reading an otherwise stable file can change it.
    return (
        metadata.st_dev,
        metadata.st_ino,
        metadata.st_mode,
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _hash_regular_file(path: Path, *, expected: os.stat_result) -> str:
    expected_bytes = expected.st_size
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as stream:
            observed = os.fstat(stream.fileno())
            if not stat.S_ISREG(observed.st_mode):
                raise OCRModelProfileError("local model file changed during verification")
            if _file_identity(observed) != _file_identity(expected):
                raise OCRModelProfileError("local model file changed during verification")
            digest = hashlib.sha256()
            total = 0
            while chunk := stream.read(1024 * 1024):
                total += len(chunk)
                if total > expected_bytes:
                    raise OCRModelProfileError("local model file changed during verification")
                digest.update(chunk)
            if (
                total != expected_bytes
                or _file_identity(os.fstat(stream.fileno())) != _file_identity(expected)
                or _file_identity(path.lstat()) != _file_identity(expected)
            ):
                raise OCRModelProfileError("local model file changed during verification")
            return digest.hexdigest()
    except (OSError, ValueError):
        raise OCRModelProfileError("local model file cannot be verified") from None


def model_directory_sha256(directory: Path) -> str:
    """SHA-256 of ordered relative paths + length + content hashes.

    Symlinks, special files, unreadable entries and unbounded trees are rejected.
    Re-running this across an attempt detects ordinary mutation, but cannot
    prevent TOCTOU if another actor can write the model directory.
    """
    path = Path(directory)
    try:
        if not path.is_absolute() or path.resolve(strict=True) != path:
            raise OCRModelProfileError("model directory must be canonical and absolute")
        if not stat.S_ISDIR(path.lstat().st_mode):
            raise OCRModelProfileError("model directory is not a real directory")

        entries: list[tuple[str, int, str]] = []
        total_bytes = 0
        directory_count = 0

        # os.walk materializes every name in a directory before applying our limits.
        # Stream entries and keep only a bounded stack of accepted subdirectories.
        pending = [(path, 0)]
        while pending:
            current, depth = pending.pop()
            if not stat.S_ISDIR(current.lstat().st_mode):
                raise OCRModelProfileError("model directory contains symlink or special entry")
            with os.scandir(current) as children:
                for child in children:
                    file_path = current / child.name
                    metadata = file_path.lstat()
                    if stat.S_ISDIR(metadata.st_mode):
                        directory_count += 1
                        if directory_count > _MAX_DIRECTORIES:
                            raise OCRModelProfileError(
                                "model directory count exceeds verification limit"
                            )
                        if depth >= _MAX_DEPTH:
                            raise OCRModelProfileError("model directory nesting exceeds limit")
                        pending.append((file_path, depth + 1))
                        continue
                    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > _MAX_FILE_BYTES:
                        raise OCRModelProfileError("model directory contains unsafe file")
                    total_bytes += metadata.st_size
                    if total_bytes > _MAX_TOTAL_BYTES or len(entries) >= _MAX_ENTRIES:
                        raise OCRModelProfileError("model directory exceeds verification limits")
                    digest = _hash_regular_file(file_path, expected=metadata)
                    entries.append(
                        (file_path.relative_to(path).as_posix(), metadata.st_size, digest)
                    )
        if not entries:
            raise OCRModelProfileError("model directory is empty")

        data = json.dumps(
            sorted(entries), ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
        return hashlib.sha256(data.encode("utf-8")).hexdigest()
    except OCRModelProfileError:
        raise
    except (OSError, RuntimeError, ValueError):
        raise OCRModelProfileError("local model directory cannot be verified") from None


def load_model_profile(raw: str | None) -> LocalOCRModelProfile:
    """Fail closed unless operator pins two exact local model trees."""
    if not isinstance(raw, str):
        raise OCRModelProfileError("local OCR model profile is required")
    try:
        if len(raw.encode("utf-8")) > 4096:
            raise ValueError("local OCR model profile exceeds size limit")
        cfg = json.loads(
            raw,
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_non_finite_json,
        )
    except (TypeError, ValueError, UnicodeError):
        raise OCRModelProfileError("invalid local OCR model profile JSON") from None
    if not isinstance(cfg, dict) or type(cfg.get("schema_version")) is not int:
        raise OCRModelProfileError("unsupported local OCR model profile schema")
    legacy = cfg["schema_version"] == 1 and set(cfg) == _PROFILE_KEYS
    mobile = (
        cfg["schema_version"] == 2
        and set(cfg) == _PROFILE_KEYS | {"model_variant"}
        and cfg["model_variant"] == "mobile"
    )
    if not (legacy or mobile):
        raise OCRModelProfileError("unsupported local OCR model profile schema")

    detector = cfg["text_detection_model_dir"]
    recognizer = cfg["text_recognition_model_dir"]
    expected_det = cfg["text_detection_sha256"]
    expected_rec = cfg["text_recognition_sha256"]
    if (
        not isinstance(detector, str)
        or not isinstance(recognizer, str)
        or detector == recognizer
        or not isinstance(expected_det, str)
        or not isinstance(expected_rec, str)
        or len(expected_det) != _SHA256_LENGTH
        or len(expected_rec) != _SHA256_LENGTH
        or any(ch not in "0123456789abcdef" for ch in expected_det + expected_rec)
    ):
        raise OCRModelProfileError("invalid model directories or SHA-256 pins")
    detector_path, recognizer_path = Path(detector), Path(recognizer)
    if detector_path.is_relative_to(recognizer_path) or recognizer_path.is_relative_to(
        detector_path
    ):
        raise OCRModelProfileError("detection and recognition model directories must be separate")
    observed_det = model_directory_sha256(detector_path)
    observed_rec = model_directory_sha256(recognizer_path)
    if not hmac.compare_digest(expected_det, observed_det) or not hmac.compare_digest(
        expected_rec, observed_rec
    ):
        raise OCRModelProfileError("pinned local OCR model files changed")

    canonical = json.dumps(
        cfg, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    return LocalOCRModelProfile(
        detector_dir=detector,
        recognizer_dir=recognizer,
        fingerprint=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        model_variant="mobile" if mobile else "default",
    )
