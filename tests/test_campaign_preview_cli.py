"""Exercise the local Campaign entry point using an actual Brief checkpoint."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
from test_campaign_brief_preflight import IMAGE_BYTES, _plan, _spec

from app.brief_compiler import BriefRequest
from app.review_service import create_run, decide_run, get_run


def test_campaign_preview_rechecks_brief_and_does_not_change_approval(tmp_path, monkeypatch):
    checkpoint = tmp_path / "checkpoints.sqlite3"
    monkeypatch.setenv("POSTER_CHECKPOINT_DB", str(checkpoint))
    draft = create_run(
        BriefRequest(brief="主标题：电动牙刷，活动价：199.90元，风格：蓝色科技风", compiler="demo")
    )
    plan = _plan(brief_run_id=draft["run_id"])
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(plan.model_dump_json(), encoding="utf-8")
    asset_file = tmp_path / "product.png"
    asset_file.write_bytes(IMAGE_BYTES)
    inputs = plan_file.read_bytes(), asset_file.read_bytes()

    def run():
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "scripts.preview_campaign",
                "--plan",
                str(plan_file),
                "--product",
                str(asset_file),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )

    pending = run()
    assert pending.returncode == 2 and not pending.stdout
    assert "Brief is not currently approved" in pending.stderr
    decide_run(draft["run_id"], True, _spec())
    before = get_run(draft["run_id"])
    first = run()
    assert first.returncode == 0, first.stderr
    assert run().stdout == first.stdout
    result = json.loads(first.stdout)
    assert result["status"] == "DRAFT"
    assert result["release_ready"] is False
    assert result["plan_fingerprint"] == plan.fingerprint()
    assert [(scene["channel"], scene["price"]) for scene in result["scenes"]] == [
        ("square", "199.90"),
        ("feed_4x5_native", "199.90"),
    ]
    assert get_run(draft["run_id"]) == before
    assert (plan_file.read_bytes(), asset_file.read_bytes()) == inputs

    asset_file.write_bytes(b"wrong-image")
    tampered = run()
    assert tampered.returncode == 2 and not tampered.stdout
    assert "original asset digest mismatch" in tampered.stderr

    asset_file.write_bytes(IMAGE_BYTES)
    plan_file.write_text(
        json.dumps({**plan.model_dump(mode="json"), "brief_spec_digest": "0" * 64}),
        encoding="utf-8",
    )
    stale = run()
    assert stale.returncode == 2 and not stale.stdout
    assert "approved Brief digest mismatch" in stale.stderr


def test_invalid_plan_and_missing_checkpoint_fail_without_preview_or_new_db(
    tmp_path, monkeypatch, capsys
):
    from scripts.preview_campaign import MAX_PLAN_BYTES, main

    checkpoint = tmp_path / "never-created.sqlite3"
    monkeypatch.setenv("POSTER_CHECKPOINT_DB", str(checkpoint))
    plan_file = tmp_path / "plan.json"
    asset_file = tmp_path / "product.png"
    asset_file.write_bytes(IMAGE_BYTES)
    args = ["--plan", str(plan_file), "--product", str(asset_file)]

    for payload, error in (
        (b" " * (MAX_PLAN_BYTES + 1), "plan must be a nonempty bounded file"),
        (b'{"private-example": true}', "invalid CampaignPlan v1 JSON"),
        (_plan().model_dump_json().encode(), "existing Brief checkpoint required"),
    ):
        plan_file.write_bytes(payload)
        with pytest.raises(SystemExit) as refused:
            main(args)
        assert refused.value.code == 2
        captured = capsys.readouterr()
        assert error in captured.err
        assert "private-example" not in captured.err
        assert not captured.out and not checkpoint.exists()
