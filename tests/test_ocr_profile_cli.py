import json

import pytest

from app.designs.ocr_model_policy import OCRModelProfileError, load_model_profile
from scripts.ocr_profile import build_profile, main


def _models(tmp_path):
    detector = tmp_path / "detector"
    recognizer = tmp_path / "recognizer"
    for directory in (detector, recognizer):
        directory.mkdir()
        (directory / "weights.bin").write_bytes(b"synthetic-model")
    return detector, recognizer


def test_build_profile_reuses_runtime_directory_digest_contract(tmp_path):
    detector, recognizer = _models(tmp_path)
    config = build_profile(detector, recognizer)
    profile = load_model_profile(json.dumps(config))
    assert profile.detector_dir == str(detector)
    assert profile.recognizer_dir == str(recognizer)
    (recognizer / "weights.bin").write_bytes(b"changed")
    with pytest.raises(OCRModelProfileError):
        load_model_profile(json.dumps(config))


def test_profile_refuses_overlapping_and_relative_paths(tmp_path):
    detector, recognizer = _models(tmp_path)
    nested = detector / "nested"
    nested.mkdir()
    (nested / "weights.bin").write_bytes(b"nested")
    for first, second in ((detector, nested), (detector, detector), (detector.name, recognizer)):
        with pytest.raises(OCRModelProfileError):
            build_profile(first, second)


def test_cli_outputs_only_json_and_no_partial_configuration(tmp_path, capsys):
    detector, recognizer = _models(tmp_path)
    args = ["--detector", str(detector), "--recognizer", str(recognizer)]
    assert main(args) == 0
    raw = capsys.readouterr()
    assert raw.err == ""
    assert load_model_profile(raw.out).detector_dir == str(detector)
    (recognizer / "weights.bin").unlink()
    assert main(args) == 1
    failed = capsys.readouterr()
    assert failed.out == ""
    assert "BLOCKED" in failed.err


def test_cli_mobile_profile_binds_exact_variant_and_model_directories(tmp_path, capsys):
    detector, recognizer = _models(tmp_path)
    args = ["--detector", str(detector), "--recognizer", str(recognizer)]
    assert main(args + ["--model-variant", "mobile"]) == 0
    raw = capsys.readouterr()
    assert raw.err == ""
    mobile = load_model_profile(raw.out)
    default = load_model_profile(json.dumps(build_profile(detector, recognizer)))
    assert mobile.model_variant == "mobile"
    assert mobile.engine_args == (str(detector), str(recognizer), mobile.fingerprint, "mobile")
    assert mobile.fingerprint != default.fingerprint
    assert main(args) == 0
    assert load_model_profile(capsys.readouterr().out) == default
