"""A retry is a revised draft, not approval or execution."""

import pytest
from test_campaign_brief_preflight import IMAGE_BYTES, _approved, _plan, _spec

from app.brief_compiler import BriefRequest
from app.campaigns.brief_preflight import CampaignBriefPreflightError
from app.campaigns.retry_scope import CampaignRetryScopeError, PriorSceneOutcome, prepare_copy_retry
from app.review_service import create_run, decide_run, get_run


def _failure(plan, **changes):
    return PriorSceneOutcome(
        **{
            "scene_id": "feed",
            "plan_fingerprint": plan.fingerprint(),
            "status": "LAYOUT_REJECTED",
        }
        | changes
    )


def test_retry_copies_only_target_copy_and_rechecks_real_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("POSTER_CHECKPOINT_DB", str(tmp_path / "retry-briefs.sqlite3"))
    run = create_run(BriefRequest(brief="主标题：电动牙刷，活动价：199.90元", compiler="demo"))
    plan = _plan(brief_run_id=run["run_id"])
    initial_plan = plan.model_dump()
    failure = _failure(plan)

    def retry():
        return prepare_copy_retry(
            plan, failure, replacement_copy="轻巧随行", original_product_bytes=IMAGE_BYTES
        )

    with pytest.raises(CampaignBriefPreflightError, match="not currently approved"):
        retry()
    decide_run(run["run_id"], True, _spec())
    checkpoint = get_run(run["run_id"])
    result = retry()
    expected = plan.model_dump()
    expected["scenes"][1]["marketing_copy"] = "轻巧随行"
    assert result.model_dump() == expected
    assert plan.model_dump() == initial_plan
    assert result.fingerprint() != plan.fingerprint()
    assert result.style_fingerprint() == plan.style_fingerprint()
    assert result.status == "DRAFT" and result.release_ready is False
    assert get_run(run["run_id"]) == checkpoint


@pytest.mark.parametrize(
    ("changes", "note"),
    [
        ({"status": "DRAFT_RENDERED"}, "not a layout failure"),
        ({"plan_fingerprint": "0" * 64}, "prior plan fingerprint"),
        ({"plan_fingerprint": "\ud800"}, "prior plan fingerprint"),
        ({"scene_id": "unknown"}, "scene is absent"),
    ],
)
def test_invalid_failure_scope_rejected_before_read(monkeypatch, changes, note):
    def forbidden(*args, **kwargs):
        pytest.fail("invalid failure scope must not invoke Brief read")

    monkeypatch.setattr("app.campaigns.retry_scope.check_campaign_brief_preflight", forbidden)
    plan = _plan()
    with pytest.raises(CampaignRetryScopeError, match=note):
        prepare_copy_retry(
            plan,
            _failure(plan, **changes),
            replacement_copy="轻巧随行",
            original_product_bytes=IMAGE_BYTES,
        )


@pytest.mark.parametrize("copy", ["", "    ", "了解更多", "a" * 101, "短文案\n多一行"])
def test_invalid_or_unchanged_copy_cannot_generate_retry(monkeypatch, copy):
    plan = _plan()

    def forbidden(*args, **kwargs):
        pytest.fail("invalid copy must not invoke Brief read")

    monkeypatch.setattr("app.campaigns.retry_scope.check_campaign_brief_preflight", forbidden)
    with pytest.raises(CampaignRetryScopeError):
        prepare_copy_retry(
            plan, _failure(plan), replacement_copy=copy, original_product_bytes=IMAGE_BYTES
        )


def test_changed_original_asset_blocks_retry(monkeypatch):
    monkeypatch.setattr("app.campaigns.brief_preflight.get_run", lambda _: _approved())
    plan = _plan()
    with pytest.raises(CampaignBriefPreflightError, match="asset digest mismatch"):
        prepare_copy_retry(
            plan, _failure(plan), replacement_copy="轻巧随行", original_product_bytes=b"changed"
        )


def test_retry_rechecks_current_brief_digest_even_after_a_matching_failure(monkeypatch):
    from decimal import Decimal

    monkeypatch.setattr(
        "app.campaigns.brief_preflight.get_run",
        lambda _: _approved(_spec().model_copy(update={"price": Decimal("201.00")})),
    )
    plan = _plan()
    with pytest.raises(CampaignBriefPreflightError, match="Brief digest mismatch"):
        prepare_copy_retry(
            plan, _failure(plan), replacement_copy="轻巧随行", original_product_bytes=IMAGE_BYTES
        )
