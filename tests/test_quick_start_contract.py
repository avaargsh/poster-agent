"""Guards the README quick-start contract without network access or API keys."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

from dotenv import dotenv_values
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTED_VERSION = "0.3.2"
DEMO_LINE = "已生成 data/examples/sample_product.png, sample_logo.png, sample_preview.png\n"
DEMO_FILES = ("sample_product.png", "sample_logo.png", "sample_preview.png")


def test_generate_demo_writes_documented_examples(tmp_path):
    example = ROOT / ".env.example"
    shutil.copy(example, tmp_path / ".env")

    # Match a clean first launch without mutating pytest's process environment.
    # Shell overrides must not silently replace the documented sample settings.
    env = os.environ.copy()
    for key in dotenv_values(example, interpolate=False):
        env.pop(key, None)
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(
        [sys.executable, "-m", "scripts.generate_demo"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == DEMO_LINE
    for name in DEMO_FILES:
        with Image.open(tmp_path / "data" / "examples" / name) as image:
            image.load()
            assert image.format == "PNG"
            assert image.size[0] > 0 and image.size[1] > 0


def test_health_returns_documented_version(tmp_path, monkeypatch):
    for key, name in [
        ("POSTER_DATA_DIR", "posters"),
        ("POSTER_EXECUTION_DB", "executions.sqlite3"),
        ("POSTER_CHECKPOINT_DB", "checkpoints.sqlite3"),
        ("POSTER_DESIGN_DB", "designs.sqlite3"),
        ("POSTER_DESIGN_ASSET_DIR", "design-assets"),
    ]:
        monkeypatch.setenv(key, str(tmp_path / name))
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == DOCUMENTED_VERSION
    assert app.version == DOCUMENTED_VERSION

    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50021)) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.text == '{"ok":true,"version":"0.3.2"}'
