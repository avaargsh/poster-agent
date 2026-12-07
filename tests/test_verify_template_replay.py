import hashlib
import json
from pathlib import Path

import pytest
from PIL import Image

from scripts.verify_template_replay import verify


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def replay(tmp_path):
    root = tmp_path / "renders"
    cases = []
    for index in range(6):
        name = f"case-{index}"
        directory = root / name
        directory.mkdir(parents=True)
        case = {"case_id": name, "template": f"layout-{index}"}
        for side, size, color in (
            ("baseline", (64, 64), "red"),
            ("candidate", (64, 80), "blue"),
        ):
            path = directory / f"{side}.png"
            Image.new("RGB", size, color).save(path)
            case[side] = {
                "width": size[0],
                "height": size[1],
                "expected_png_sha256": digest(path),
            }
        cases.append(case)
    reference = tmp_path / "reference.json"
    reference.write_text(json.dumps({"schema_version": 1, "cases": cases}))
    return reference, root


def test_all_twelve_real_png_files_match(replay):
    reference, root = replay
    result = verify(reference, digest(reference), root)
    assert result["matched_pngs"] == 12
    assert result["case_count"] == 6
    assert result["scope"] == "png_file_identity_only"


@pytest.mark.parametrize(
    "defect", ["missing", "swap", "fake", "dimensions", "duplicate", "symlink"]
)
def test_invalid_evidence_fails_closed(replay, defect):
    reference, root = replay
    path = root / "case-0" / "baseline.png"
    payload = json.loads(reference.read_text())
    if defect == "missing":
        path.unlink()
    elif defect == "swap":
        path.write_bytes((path.parent / "candidate.png").read_bytes())
    elif defect == "fake":
        path.write_bytes(b"not a png")
        payload["cases"][0]["baseline"]["expected_png_sha256"] = digest(path)
    elif defect == "dimensions":
        payload["cases"][0]["baseline"]["width"] = 65
    elif defect == "duplicate":
        payload["cases"][1]["case_id"] = "case-0"
    else:
        real = path.with_name("real.png")
        path.rename(real)
        path.symlink_to(real)
    reference.write_text(json.dumps(payload))
    with pytest.raises(ValueError):
        verify(reference, digest(reference), root)


def test_reference_must_match_independent_pin(replay):
    reference, root = replay
    expected = digest(reference)
    reference.write_text(reference.read_text() + "\n")
    with pytest.raises(ValueError, match="reference digest"):
        verify(reference, expected, root)
