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


@pytest.mark.parametrize("flags", [[], ["-O"]])
@pytest.mark.parametrize("fault", ["status", "pending_approval", "background", "price"])
def test_verify_rejects_invalid_pending_checkpoint_before_replay(tmp_path, flags, fault):
    code = """
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from scripts import langgraph_checkpoint_compat as compat

compat.assert_versions = lambda expected: None
brief = ModuleType("app.brief_compiler")
brief.BriefRequest = SimpleNamespace(model_validate=lambda value: value)
review = ModuleType("app.review_service")
review.ReviewConflict = type("ReviewConflict", (Exception,), {})
schemas = ModuleType("app.schemas")
schemas.PosterSpec = object
workflows = ModuleType("app.workflows")
workflows.review_graph = SimpleNamespace()
calls = []
root, fault = Path(sys.argv[1]), sys.argv[2]
state = {
    "status": "WAITING_CONFIRMATION", "pending_approval": True,
    "background_generation_started": False, "draft": {"fields": {"price": "199"}},
}
if fault == "status":
    state["status"] = "APPROVED"
elif fault == "pending_approval":
    state["pending_approval"] = False
elif fault == "background":
    state["background_generation_started"] = True
else:
    state["draft"]["fields"]["price"] = "188"

def get_run(run_id):
    calls.append(run_id)
    return state

def unexpected(*args, **kwargs):
    raise RuntimeError("invalid checkpoint reached replay or decision")

review.get_run = get_run
review.create_run = unexpected
review.decide_run = unexpected
sys.modules["app.brief_compiler"] = brief
sys.modules["app.review_service"] = review
sys.modules["app.schemas"] = schemas
sys.modules["app.workflows"] = workflows
fixture = root / "fixture.sqlite"
fixture.touch()
manifest = root / "manifest.json"
manifest.write_text(json.dumps({"pending": "pending-1", "request": {}}))
try:
    compat.verify(fixture, manifest)
except AssertionError as exc:
    if calls != ["pending-1"] or "Checkpoint migration invariant failed: verify" not in str(exc):
        raise RuntimeError("invalid checkpoint was not rejected by the expected invariant")
else:
    raise RuntimeError("invalid migrated checkpoint accepted")
"""
    result = subprocess.run(
        [sys.executable, *flags, "-c", code, str(tmp_path), fault],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
