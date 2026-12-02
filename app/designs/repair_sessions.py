"""Persistent review sessions, not automatic repair execution or global admission."""

import json
import re
import sqlite3
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from .approvals import snapshot_digests
from .errors import IdempotencyConflictError, NotFoundError, RevisionConflictError, StorageError
from .repair_progress import RepairProgressRequest, RepairRunRef, summarize_repair_progress
from .reviewer_auth import ReviewerContext
from .visual_comparison import BackgroundTransitionEvidence
from .visual_critic import VisualSourceMismatch
from .visual_runs import VisualRunJournal, _result

SessionId = Annotated[str, StringConstraints(pattern=r"^repair_[0-9a-f]{32}$")]


class CreateRepairSession(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: SessionId
    baseline: RepairRunRef
    max_rounds: Annotated[int, Field(ge=1, le=3, strict=True)] = 3


class AppendRepairRun(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: Annotated[int, Field(ge=1, le=4, strict=True)]
    run: RepairRunRef


class RepairSessionStore:
    def __init__(self, repository, document_id: str, principal: str, policy: str):
        self.repository = repository
        self.document_id = document_id
        self.principal = principal
        self.policy = policy

    def _find(self, db, session_id):
        row = db.execute(
            "SELECT * FROM design_repair_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is not None and (
            row["document_id"] != self.document_id
            or row["principal_id"] != self.principal
            or row["policy_digest"] != self.policy
        ):
            raise NotFoundError()
        return row

    @staticmethod
    def _chain(row):
        try:
            chain = RepairProgressRequest.model_validate(
                {"runs": json.loads(row["runs_json"]), "max_rounds": row["max_rounds"]}
            )
            if len(chain.runs) > chain.max_rounds + 1:
                raise ValueError("session budget exceeded")
            return chain
        except (ValidationError, ValueError, TypeError):
            raise StorageError() from None

    def _head(self, db):
        row = db.execute(
            "SELECT revision FROM heads WHERE document_id = ?", (self.document_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError()
        return row["revision"]

    def _background_transition(self, db, before, after):
        """Resolve the exact committed application, never a client-supplied bypass."""
        revision = db.execute(
            """
            SELECT command_id FROM revisions WHERE document_id = ? AND revision = ?
            """,
            (self.document_id, after["revision"]),
        ).fetchone()
        if revision is None:
            raise StorageError()
        command = revision["command_id"]
        if not isinstance(command, str) or not re.fullmatch(r"apply_mask_[0-9a-f]{32}", command):
            return None
        operation = command.removeprefix("apply_")
        candidate = db.execute(
            """
            SELECT candidate_sha256 FROM design_background_candidates WHERE operation_id = ?
            """,
            (operation,),
        ).fetchone()
        if candidate is None or not isinstance(candidate["candidate_sha256"], str):
            raise StorageError()
        proof = self.repository._verify_background_application_transition(
            db,
            self.document_id,
            before["revision"],
            operation,
            candidate["candidate_sha256"],
            reviewer=ReviewerContext(self.principal, self.policy),
        )
        evidence = BackgroundTransitionEvidence(
            document_id=proof["document_id"],
            source_revision=proof["source_revision"],
            applied_revision=proof["applied_revision"],
            operation_id=proof["operation_id"],
            source_approval_id=proof["source_approval_id"],
            result_approval_id=proof["result_approval_id"],
            source_png_sha256=proof["source_png_sha256"],
            result_png_sha256=proof["result_png_sha256"],
            rasterizer=proof["rasterizer"],
        )
        if (
            not evidence.matches(before, after)
            or before["svg_sha256"] != proof["source_svg_sha256"]
            or after["svg_sha256"] != proof["result_svg_sha256"]
        ):
            raise VisualSourceMismatch()
        return evidence

    def _report(self, db, session_id, chain, *, reject_incompatible_background=False):
        runs, assets = [], []
        for ref in chain.runs:
            row = VisualRunJournal._find(db, ref.operation_id)
            if row is None:
                raise NotFoundError()
            VisualRunJournal._authorize(
                row, self.document_id, ref.revision, self.principal, self.policy, None
            )
            run = _result(row, replayed=False)
            if run["status"] == "EXECUTING":
                raise RevisionConflictError()
            document = self.repository._load_revision(db, self.document_id, ref.revision)
            spec, manifest = snapshot_digests(document)
            if spec != run["spec_digest"] or manifest != run["asset_manifest_digest"]:
                raise VisualSourceMismatch()
            runs.append(run)
            assets.append(
                sorted(
                    (item.model_dump(mode="json") for item in document.asset_refs),
                    key=lambda item: item["asset_id"],
                )
            )
        transitions = {}
        for before, after in zip(runs, runs[1:], strict=False):
            if before["status"] != "EXECUTED" or after["status"] != "EXECUTED":
                continue
            evidence = self._background_transition(db, before, after)
            if evidence is not None:
                transitions[after["revision"]] = evidence
        result = summarize_repair_progress(
            runs, assets, max_rounds=chain.max_rounds, background_transitions=transitions
        )
        # A newly appended, proven background transition must be comparable
        # under the same critic/renderer context. Reject before persisting
        # instead of consuming a round and closing an otherwise open session.
        # Historical reports and ordinary typography comparisons stay readable.
        if (
            reject_incompatible_background
            and chain.runs[-1].revision in transitions
            and result["comparisons"][-1]["reason"] == "SOURCE_CONTEXT_CHANGED"
        ):
            raise VisualSourceMismatch()
        is_open = result["next_action"] in ("REVIEW_FIRST_PROPOSAL", "REVIEW_NEXT_PROPOSAL")
        return {
            **result,
            "session_id": session_id,
            "version": len(chain.runs),
            "state": "OPEN" if is_open else "REVIEW_REQUIRED",
            "current_head": self._head(db) == chain.runs[-1].revision,
            "runs": [ref.model_dump(mode="json") for ref in chain.runs],
        }

    def create(self, payload: CreateRepairSession) -> tuple[dict, bool]:
        try:
            with self.repository._write_transaction() as db:
                old = self._find(db, payload.session_id)
                if old is not None:
                    chain = self._chain(old)
                    if chain.runs[0] != payload.baseline or chain.max_rounds != payload.max_rounds:
                        raise IdempotencyConflictError()
                    return self._report(db, payload.session_id, chain), False
                chain = RepairProgressRequest(
                    runs=[payload.baseline], max_rounds=payload.max_rounds
                )
                report = self._report(db, payload.session_id, chain)
                if not report["current_head"]:
                    raise RevisionConflictError()
                db.execute(
                    """
                    INSERT INTO design_repair_sessions
                    (session_id, document_id, principal_id, policy_digest, max_rounds, runs_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        payload.session_id,
                        self.document_id,
                        self.principal,
                        self.policy,
                        chain.max_rounds,
                        json.dumps(report["runs"]),
                    ),
                )
                return report, True
        except sqlite3.Error:
            raise StorageError() from None

    def list(self, *, limit: int, after: str | None = None) -> dict:
        """Discover owned sessions in stable ID order without running models."""
        try:
            with self.repository._write_transaction() as db:
                head = self._head(db)
                rows = db.execute(
                    """
                    SELECT * FROM design_repair_sessions
                    WHERE document_id = ? AND principal_id = ? AND policy_digest = ?
                      AND session_id > ?
                    ORDER BY session_id LIMIT ?
                    """,
                    (self.document_id, self.principal, self.policy, after or "", limit + 1),
                ).fetchall()
                sessions = []
                for row in rows[:limit]:
                    chain = self._chain(row)
                    sessions.append(
                        {
                            "session_id": row["session_id"],
                            "baseline_revision": chain.runs[0].revision,
                            "current_revision": chain.runs[-1].revision,
                            "version": len(chain.runs),
                            "max_rounds": chain.max_rounds,
                            "remaining_rounds": chain.max_rounds - len(chain.runs) + 1,
                            "current_head": head == chain.runs[-1].revision,
                        }
                    )
                return {
                    "schema_version": 1,
                    "document_id": self.document_id,
                    "sessions": sessions,
                    "next_cursor": sessions[-1]["session_id"] if len(rows) > limit else None,
                }
        except sqlite3.Error:
            raise StorageError() from None

    def get(self, session_id: str) -> dict:
        try:
            with self.repository._write_transaction() as db:
                row = self._find(db, session_id)
                if row is None:
                    raise NotFoundError()
                return self._report(db, session_id, self._chain(row))
        except sqlite3.Error:
            raise StorageError() from None

    def append(self, session_id: str, payload: AppendRepairRun) -> dict:
        try:
            with self.repository._write_transaction() as db:
                row = self._find(db, session_id)
                if row is None:
                    raise NotFoundError()
                chain = self._chain(row)
                version = len(chain.runs)
                if payload.expected_version < version:
                    if chain.runs[payload.expected_version] != payload.run:
                        raise IdempotencyConflictError()
                    return self._report(db, session_id, chain)
                if payload.expected_version != version:
                    raise RevisionConflictError()
                previous = self._report(db, session_id, chain)
                if previous["state"] != "OPEN" or previous["remaining_rounds"] == 0:
                    raise RevisionConflictError()
                if (
                    payload.run.revision != chain.runs[-1].revision + 1
                    or payload.run.revision != self._head(db)
                    or payload.run.operation_id in {ref.operation_id for ref in chain.runs}
                ):
                    raise RevisionConflictError()
                updated = RepairProgressRequest(
                    runs=[*chain.runs, payload.run], max_rounds=chain.max_rounds
                )
                report = self._report(
                    db, session_id, updated, reject_incompatible_background=True
                )
                db.execute(
                    "UPDATE design_repair_sessions SET runs_json = ? WHERE session_id = ?",
                    (json.dumps(report["runs"]), session_id),
                )
                return report
        except sqlite3.Error:
            raise StorageError() from None
