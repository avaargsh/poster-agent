"""Generate the existing DesignDocument OCR profile from pre-provisioned local files."""

import argparse
import json
import sys
from pathlib import Path

from app.designs.ocr_model_policy import (
    OCRModelProfileError,
    load_model_profile,
    model_directory_sha256,
)


def build_profile(
    detector: str | Path,
    recognizer: str | Path,
    *,
    model_variant: str = "default",
) -> dict:
    if model_variant not in ("default", "mobile"):
        raise OCRModelProfileError("unsupported local OCR model variant")
    det, rec = Path(detector), Path(recognizer)
    if not det.is_absolute() or not rec.is_absolute():
        raise OCRModelProfileError("model directories must be canonical and absolute")
    if det.is_relative_to(rec) or rec.is_relative_to(det):
        raise OCRModelProfileError("detection and recognition model directories must be separate")
    config = {
        "schema_version": 1,
        "text_detection_model_dir": str(det),
        "text_recognition_model_dir": str(rec),
        "text_detection_sha256": model_directory_sha256(det),
        "text_recognition_sha256": model_directory_sha256(rec),
    }
    if model_variant == "mobile":
        config.update(schema_version=2, model_variant="mobile")
    # Reuse the actual runtime admission contract before emitting any JSON.
    load_model_profile(json.dumps(config))
    return config


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--detector", required=True)
    parser.add_argument("--recognizer", required=True)
    parser.add_argument("--model-variant", choices=("default", "mobile"), default="default")
    args = parser.parse_args(argv)
    try:
        config = build_profile(args.detector, args.recognizer, model_variant=args.model_variant)
    except OCRModelProfileError as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
