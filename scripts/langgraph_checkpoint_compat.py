"""Two-process, two-version migration gate for persisted LangGraph reviews.

Run 'seed' with the currently locked dependencies, then 'verify' with the
proposed upgraded dependencies on THE SAME SQLite database. No paid models,
network calls, production data, or temporary in-memory checkpointers.
"""

from __future__ import annotations

import argparse
import json
import os
from importlib.metadata import version
from pathlib import Path

BRIEF = "主标题：双十一电动牙刷，活动价199元，原价399元，风格：科技蓝色"
INCOMPLETE = "主标题：双十一电动牙刷，请设计有高级感的促销海报"
KEY = "compat-old-checkpoint-brief-001"
SPEC = {
    "title": "双十一电动牙刷",
    "subtitle": "品质生活 · 限时优惠",
    "price": "199",
    "original_price": "399",
    "style": "科技蓝色",
    "cta": "立即抢购",
    "background_mode": "local",
}

BASELINE = {
    "langgraph": "1.2.16",
    "langgraph-checkpoint": "4.3.0",
    "langgraph-checkpoint-sqlite": "3.1.2",
}
TARGET = {
    "langgraph": "1.2.19",
    "langgraph-checkpoint": "4.3.1",
    "langgraph-checkpoint-sqlite": "3.1.3",
}


def assert_versions(expected: dict[str, str]) -> None:
    current = {name: version(name) for name in expected}
    if current != expected:
        raise AssertionError(f"Incorrect migration environment: {current} != {expected}")
    print(f"Resolved LangGraph versions: {current}", flush=True)


def _require(condition: bool, invariant: str) -> None:
    """Keep acceptance invariants active even under python -O."""
    if not condition:
        raise AssertionError(f"Checkpoint migration invariant failed: {invariant}")


def seed(database: Path, manifest: Path) -> None:
    assert_versions(BASELINE)
    from app.brief_compiler import BriefRequest
    from app.review_service import create_run, decide_run
    from app.schemas import PosterSpec

    if database.exists() or manifest.exists():
        raise RuntimeError("Refusing to overwrite pre-existing checkpoint fixture")

    stable_request = BriefRequest(brief=BRIEF, compiler="demo")
    pending = create_run(stable_request, idempotency_key=KEY)
    _require(pending["pending_approval"] is True, "seed pending approval")
    _require(pending["status"] == "WAITING_CONFIRMATION", "seed pending status")

    rejected = create_run(stable_request)
    rejected = decide_run(rejected["run_id"], False, None)
    _require(rejected["status"] == "REJECTED", "seed rejection status")

    approved = create_run(stable_request)
    approved = decide_run(approved["run_id"], True, PosterSpec.model_validate(SPEC))
    _require(approved["status"] == "APPROVED", "seed approval status")

    incomplete = create_run(BriefRequest(brief=INCOMPLETE, compiler="demo"))
    _require(incomplete["status"] == "WAITING_INPUT", "seed incomplete status")
    _require(incomplete["pending_approval"] is True, "seed incomplete approval")

    records = {
        "pending": pending["run_id"],
        "rejected": rejected["run_id"],
        "approved": approved["run_id"],
        "incomplete": incomplete["run_id"],
        "key": KEY,
        "request": stable_request.model_dump(mode="json"),
        "confirmed_spec": approved["confirmed_spec"],
    }
    _require(database.exists(), "seed database missing")
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Baseline persisted: pending/rejected/approved/missing-field checkpoints", flush=True)


def verify(database: Path, manifest: Path) -> None:
    assert_versions(TARGET)
    if not database.is_file() or not manifest.is_file():
        raise RuntimeError("Old-version SQLite checkpoint fixture is missing")

    from app.brief_compiler import BriefRequest
    from app.review_service import ReviewConflict, create_run, decide_run, get_run
    from app.schemas import PosterSpec
    from app.workflows import review_graph

    saved = json.loads(manifest.read_text(encoding="utf-8"))
    stable_request = BriefRequest.model_validate(saved["request"])

    async def no_second_extraction(_request):
        raise AssertionError("Already-checkpointed extract node ran again across version upgrade")

    # Fail closed: new version may read and resume an approval, but must not
    # repeat previously checkpointed extraction or issue an external call.
    review_graph.compile_brief = no_second_extraction

    pending = get_run(saved["pending"])
    _require(pending["status"] == "WAITING_CONFIRMATION", "verify pending status")
    _require(pending["pending_approval"] is True, "verify pending approval")
    _require(pending["background_generation_started"] is False, "verify background generation")
    _require(pending["draft"]["fields"]["price"] == "199", "verify pending price")

    replayed = create_run(stable_request, idempotency_key=KEY)
    _require(replayed["run_id"] == saved["pending"], "verify replay identity")
    _require(replayed["draft"] == pending["draft"], "verify replay draft")

    approved = get_run(saved["approved"])
    _require(approved["status"] == "APPROVED", "verify approved status")
    _require(approved["pending_approval"] is False, "verify approved pending flag")
    _require(approved["confirmed_spec"] == saved["confirmed_spec"], "verify approved spec")
    _require(
        decide_run(saved["approved"], True, PosterSpec.model_validate(SPEC)) == approved,
        "verify approved replay",
    )
    try:
        decide_run(
            saved["approved"],
            True,
            PosterSpec.model_validate({**SPEC, "price": "188"}),
        )
    except ReviewConflict:
        pass
    else:
        raise AssertionError("Modified approval unexpectedly accepted on an old checkpoint")

    rejected = get_run(saved["rejected"])
    _require(rejected["status"] == "REJECTED", "verify rejected status")
    _require(rejected["pending_approval"] is False, "verify rejected pending flag")
    _require(decide_run(saved["rejected"], False, None) == rejected, "verify rejected replay")

    incomplete = get_run(saved["incomplete"])
    _require(incomplete["status"] == "WAITING_INPUT", "verify incomplete status")
    _require(incomplete["pending_approval"] is True, "verify incomplete approval")

    resumed = decide_run(saved["pending"], True, PosterSpec.model_validate(SPEC))
    _require(resumed["status"] == "APPROVED", "verify resumed status")
    _require(resumed["pending_approval"] is False, "verify resumed pending flag")
    _require(resumed["confirmed_spec"]["price"] == "199", "verify resumed price")
    _require(
        decide_run(saved["pending"], True, PosterSpec.model_validate(SPEC)) == resumed,
        "verify resumed replay",
    )
    _require(get_run(saved["pending"])["status"] == "APPROVED", "verify persisted resumed status")
    print("Upgraded version read/replayed/resumed original SQLite checkpoints", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("seed", "verify"))
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    args = parser.parse_args()
    os.environ["POSTER_CHECKPOINT_DB"] = str(args.database.resolve())
    if args.phase == "seed":
        seed(args.database, args.manifest)
    else:
        verify(args.database, args.manifest)


if __name__ == "__main__":
    main()
