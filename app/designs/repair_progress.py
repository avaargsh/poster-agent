"""Advisory repair progress over an explicitly supplied chain of journaled runs.

This is not a durable workflow, attempt counter, or authorization to execute.
"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .visual_comparison import BackgroundTransitionEvidence, compare_visual_runs


class RepairRunRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: Annotated[int, Field(ge=1, strict=True)]
    operation_id: Annotated[str, StringConstraints(pattern=r"^vlm_[0-9a-f]{32}$")]


class RepairProgressRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    runs: Annotated[list[RepairRunRef], Field(min_length=1, max_length=4)]
    max_rounds: Annotated[int, Field(ge=1, le=3, strict=True)] = 3

    @model_validator(mode="after")
    def validate_chain(self):
        if len({run.operation_id for run in self.runs}) != len(self.runs):
            raise ValueError("operation IDs must be unique")
        for before, after in zip(self.runs, self.runs[1:], strict=False):
            if after.revision != before.revision + 1:
                raise ValueError("run revisions must be consecutive")
        return self


def summarize_repair_progress(
    runs: list[dict],
    assets: list,
    *,
    max_rounds: int,
    background_transitions: dict[int, BackgroundTransitionEvidence] | None = None,
) -> dict:
    """Use verified journal records and matching historical asset snapshots."""
    completed = len(runs) - 1
    transitions = background_transitions or {}
    comparisons = [
        compare_visual_runs(
            before,
            after,
            same_assets=assets[i] == assets[i + 1],
            background_transition=transitions.get(after["revision"]),
        )
        for i, (before, after) in enumerate(zip(runs, runs[1:], strict=False))
    ]
    initial = runs[0]
    if initial["status"] != "EXECUTED":
        action, reason = "MANUAL_REVIEW", "RUN_NOT_EXECUTED"
    elif not initial["findings"]:
        action, reason = "REVIEW_AND_STOP", None
    else:
        action, reason = "REVIEW_FIRST_PROPOSAL", None

    if comparisons:
        if action != "REVIEW_FIRST_PROPOSAL" or any(
            item["next_action"] != "REVIEW_NEXT_PROPOSAL" for item in comparisons[:-1]
        ):
            action, reason = "MANUAL_REVIEW", "PRIOR_REVIEW_REQUIRED"
        else:
            latest = comparisons[-1]
            action, reason = latest["next_action"], latest["reason"]

    if completed > max_rounds:
        action, reason = "MANUAL_REVIEW", "ROUND_LIMIT_EXCEEDED"
    elif completed == max_rounds and action == "REVIEW_NEXT_PROPOSAL":
        action, reason = "MANUAL_REVIEW", "ROUND_LIMIT_REACHED"

    return {
        "schema_version": 1,
        "document_id": initial["document_id"],
        "baseline_revision": initial["revision"],
        "current_revision": runs[-1]["revision"],
        "operation_ids": [run["operation_id"] for run in runs],
        "max_rounds": max_rounds,
        "observed_rounds": completed,
        "remaining_rounds": max(0, max_rounds - completed),
        "comparisons": comparisons,
        "next_action": action,
        "reason": reason,
        "requires_human_review": True,
        "model_execution_attested": False,
        "quality_verified": False,
        "repair_authorized": False,
        "release_ready": False,
    }
