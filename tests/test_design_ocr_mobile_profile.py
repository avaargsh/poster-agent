import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import ocr_provider
from app.designs.ocr_model_policy import (
    OCRModelProfileError,
    load_model_profile,
    model_directory_sha256,
)


def build_profile(detector, recognizer, *, model_variant=None):
    profile = {
        "schema_version": 1,
        "text_detection_model_dir": str(detector),
        "text_detection_sha256": model_directory_sha256(detector),
        "text_recognition_model_dir": str(recognizer),
        "text_recognition_sha256": model_directory_sha256(recognizer),
    }
    if model_variant is not None:
        profile.update(schema_version=2, model_variant=model_variant)
    return profile


@pytest.fixture
def directories(tmp_path):
    pair = (tmp_path / "detector", tmp_path / "recognizer")
    for item in pair:
        item.mkdir()
        (item / "weights.bin").write_bytes(b"test-model")
    return pair


def test_default_profile_keeps_identity_and_engine_arguments(directories):
    cfg = build_profile(*directories)
    profile = load_model_profile(json.dumps(cfg))
    expected = hashlib.sha256(
        json.dumps(cfg, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    assert cfg["schema_version"] == 1 and "model_variant" not in cfg
    assert profile.fingerprint == expected
    assert profile.engine_args == (*map(str, directories), expected)


def test_mobile_uses_only_predefined_runtime_names_and_distinct_cache(directories, monkeypatch):
    cfg = build_profile(*directories, model_variant="mobile")
    profile = load_model_profile(json.dumps(cfg))
    default = load_model_profile(json.dumps(build_profile(*directories)))
    calls = []

    def fake_engine(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(predict=lambda _: ())

    monkeypatch.setitem(sys.modules, "paddleocr", SimpleNamespace(PaddleOCR=fake_engine))
    ocr_provider.invalidate_local_engine_cache()
    try:
        for item in (default, profile, profile):
            ocr_provider.recognize(Path("image.png"), model_dirs=item.engine_args)
        assert len(calls) == 2
        assert "text_detection_model_name" not in calls[0]
        assert "text_recognition_model_name" not in calls[0]
        assert calls[1]["text_detection_model_name"] == "PP-OCRv5_mobile_det"
        assert calls[1]["text_recognition_model_name"] == "PP-OCRv5_mobile_rec"
        assert calls[1]["text_detection_model_dir"] == str(directories[0])
        assert profile.fingerprint != default.fingerprint
    finally:
        ocr_provider.invalidate_local_engine_cache()


@pytest.mark.parametrize(
    "overrides",
    [
        {"schema_version": 1, "model_variant": "mobile"},
        {"schema_version": 2},
        {"schema_version": 2, "model_variant": "other"},
        {"schema_version": 2, "model_variant": "mobile", "model_url": "https://example.invalid"},
    ],
)
def test_invalid_variant_and_schema_rejected(directories, overrides):
    with pytest.raises(OCRModelProfileError):
        load_model_profile(json.dumps(build_profile(*directories) | overrides))
