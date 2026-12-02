"""Exercise the real workflow shell with a simulator, never actual model inference."""

import json
import os
import subprocess
import textwrap
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/container-smoke.yml"


@pytest.mark.parametrize(
    ("variant", "observed_variant", "image_id", "success"),
    [
        ("mobile", "mobile", "sha256:" + "a" * 64, True),
        ("default", "", "sha256:" + "a" * 64, True),
        ("mobile", "", "sha256:" + "a" * 64, False),
        ("default", "mobile", "sha256:" + "a" * 64, False),
        ("mobile", "mobile", "not-an-image-id", False),
    ],
)
def test_receipt_publishes_only_matching_verified_profile(
    tmp_path, variant, observed_variant, image_id, success,
):
    step = WORKFLOW.read_text().split(
        "      - name: Explicit real OCR inference on synthetic input only\n", 1
    )[1].split("      - name: Upload verified container OCR receipt\n", 1)[0]
    shell = textwrap.dedent(step.split("        run: |\n", 1)[1])
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "provision_mobile_ocr_smoke.sh").write_text(
        'mkdir -p "$1/detector" "$1/recognizer"\n'
    )
    summary = {"probe": {"ocr_lines": 7, "valid_bboxes": 7}, "benchmark": None}
    if observed_variant:
        summary["probe"].update(model_variant=observed_variant, model_profile_sha256="x" * 64)
    env = os.environ | {
        "OCR_MODEL_VARIANT": variant,
        "GITHUB_SHA": "1" * 40,
        "GITHUB_RUN_ID": "12",
        "GITHUB_RUN_ATTEMPT": "2",
        "IMAGE_ID": image_id,
        "RUNNER_TEMP": str(tmp_path),
        "VERIFIED": json.dumps(summary),
        "OCR_TEST_TRACE": str(tmp_path / "trace"),
    }
    fake = r'''
git() { printf '%s\n' "$GITHUB_SHA"; }
docker() {
  case "$*" in
    "compose ps -q poster") printf 'poster-container\n' ;;
    inspect*) printf '%s\n' "$IMAGE_ID" ;;
    *"mktemp -d"*) printf '/tmp/poster-ocr.ABC123\n' ;;
    *"tar -xf"*) cat >/dev/null ;;
    *"cat /tmp/poster-ocr.ABC123/verified.json") printf '%s\n' "$VERIFIED" ;;
    *"scripts."*) printf '%s\n' "$*" >> "$OCR_TEST_TRACE" ;;
    *"rm -rf"*) ;;
    *) printf 'Unexpected simulated docker command: %s\n' "$*" >&2; return 42 ;;
  esac
}
'''
    result = subprocess.run(
        ["bash", "-c", fake + shell], cwd=tmp_path, env=env,
        text=True, capture_output=True, timeout=10,
    )
    output = tmp_path / "container-ocr-verified.json"
    assert (result.returncode == 0) is success, result.stderr
    if not success:
        assert not output.exists() or output.stat().st_size == 0
        return
    receipt = json.loads(output.read_text())
    assert receipt["model_variant"] == variant
    assert receipt["source_commit"] == "1" * 40
    assert receipt["image_id"] == image_id
    assert (receipt["run_id"], receipt["run_attempt"]) == ("12", "2")
    assert receipt["verification"] == summary
    trace = (tmp_path / "trace").read_text()
    assert ("--model-profile /tmp/poster-ocr.ABC123/profile.json" in trace) is (variant == "mobile")
