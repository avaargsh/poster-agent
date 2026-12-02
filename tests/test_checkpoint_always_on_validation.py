"""Migration acceptance checks must survive Python optimization."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("flags", [[], ["-O"]])
def test_seed_rejects_invalid_pending_checkpoint(tmp_path, flags):
    # Isolate the review service; no real models, database writes, or network.
    code = """
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from scripts import langgraph_checkpoint_compat as compat

compat.assert_versions = lambda expected: None
brief = ModuleType("app.brief_compiler")
brief.BriefRequest = lambda **kwargs: SimpleNamespace(**kwargs)
review = ModuleType("app.review_service")
schemas = ModuleType("app.schemas")
schemas.PosterSpec = object
calls = []

def create_run(*args, **kwargs):
    calls.append(1)
    if len(calls) != 1:
        raise RuntimeError("invalid checkpoint was not rejected immediately")
    return {"pending_approval": False, "status": "WAITING_CONFIRMATION"}

review.create_run = create_run
review.decide_run = lambda *args: None
sys.modules["app.brief_compiler"] = brief
sys.modules["app.review_service"] = review
sys.modules["app.schemas"] = schemas
root = Path(sys.argv[1])
try:
    compat.seed(root / "fixture.sqlite", root / "manifest.json")
except AssertionError:
    if len(calls) != 1 or (root / "manifest.json").exists():
        raise RuntimeError("invalid seed was not rejected before publication")
else:
    raise RuntimeError("invalid pending checkpoint accepted")
"""
    result = subprocess.run(
        [sys.executable, *flags, "-c", code, str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
