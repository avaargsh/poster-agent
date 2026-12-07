import hashlib

import pytest

from scripts.replay_template_snapshots import check_environment


def test_environment_guard(tmp_path):
    files = {}
    for label in ("lock", "font", "brand"):
        path = tmp_path / label
        path.write_bytes(label.encode())
        files[label] = path
    identity = [
        f"{hashlib.sha256(b'lock').hexdigest()}  uv.lock",
        f"{hashlib.sha256(b'font').hexdigest()}  "
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        f"{hashlib.sha256(b'brand').hexdigest()}  docs/examples/brand-registry.synthetic.json",
        "Python 3.12.16",
        "CairoSVG 2.9.1 Pillow 13.0.0",
    ]
    args = dict(identity=identity, files=files, python="3.12.16", cairo="2.9.1", pillow="13.0.0")
    check_environment(**args)
    for key in ("python", "cairo", "pillow"):
        with pytest.raises(ValueError, match="runtime version mismatch"):
            check_environment(**(args | {key: "0.0.0"}))
    for name, path in files.items():
        raw = path.read_bytes()
        path.write_bytes(b"changed")
        with pytest.raises(ValueError, match=f"{name} digest mismatch"):
            check_environment(**args)
        path.write_bytes(raw)
    with pytest.raises(ValueError, match="invalid historical identity"):
        check_environment(**(args | {"identity": identity[:-1]}))
