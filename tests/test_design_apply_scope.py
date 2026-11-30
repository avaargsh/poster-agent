"""Background application requires an explicit, independent local reviewer scope."""

import hashlib
import json

import pytest
from fastapi import FastAPI, Request

from app.designs.reviewer_auth import ReviewerAccessError, reviewer_for_request


TOKEN = "test-apply-reviewer-" + "A" * 40


def _request(scopes, *, token=TOKEN):
    app = FastAPI()
    if scopes is not None:
        app.state.design_reviewer_policy_raw = json.dumps(
            {
                "reviewer-one": {
                    "token_sha256": hashlib.sha256(TOKEN.encode()).hexdigest(),
                    "scopes": scopes,
                }
            }
        )
    headers = [] if token is None else [(b"authorization", f"Bearer {token}".encode())]
    return Request({"type": "http", "app": app, "headers": headers})


@pytest.mark.parametrize("scopes", [["export"], ["approve"], ["audit.read"]])
def test_existing_reviewer_scopes_do_not_allow_background_application(scopes):
    with pytest.raises(ReviewerAccessError) as caught:
        reviewer_for_request(_request(scopes), "repair.apply")
    assert caught.value.status == 403


def test_explicit_apply_scope_preserves_policy_binding():
    request = _request(["export", "repair.apply"])
    export = reviewer_for_request(request, "export")
    apply = reviewer_for_request(request, "repair.apply")
    assert apply == export
    assert apply.principal_id == "reviewer-one"
    assert len(apply.policy_digest) == 64


@pytest.mark.parametrize("scope", ["approve", "export", "audit.read"])
def test_apply_only_scope_does_not_grant_existing_permissions(scope):
    with pytest.raises(ReviewerAccessError) as caught:
        reviewer_for_request(_request(["repair.apply"]), scope)
    assert caught.value.status == 403


def test_apply_scope_never_falls_back_to_anonymous_reviewer():
    with pytest.raises(ReviewerAccessError) as caught:
        reviewer_for_request(_request(None), "repair.apply")
    assert caught.value.status == 403


def test_apply_scope_requires_authenticated_bearer():
    with pytest.raises(ReviewerAccessError) as caught:
        reviewer_for_request(_request(["repair.apply"], token=None), "repair.apply")
    assert caught.value.status == 401


def test_apply_scope_changes_policy_digest():
    before = reviewer_for_request(_request(["export"]), "export")
    after = reviewer_for_request(_request(["export", "repair.apply"]), "export")
    assert before.policy_digest != after.policy_digest


def test_unknown_scope_still_invalidates_policy():
    with pytest.raises(ReviewerAccessError) as caught:
        reviewer_for_request(_request(["repair.apply", "repair.admin"]), "repair.apply")
    assert caught.value.status == 503
