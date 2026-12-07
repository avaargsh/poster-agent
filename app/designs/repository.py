"""SQLite-backed design repository with content-addressed assets.

The repository is the only writer of design state.  Every mutation runs in an
explicit ``BEGIN IMMEDIATE`` transaction with a revision check; assets are
published atomically before a document can reference them.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import sqlite3
import stat
import uuid
import warnings
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Iterator

from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError

from .approvals import ApprovalRequest, snapshot_digests
from .brand_kit import (
    BrandPolicyError,
    apply_brand_to_new_design,
    validate_brand_document,
    validate_brand_transition,
)
from .brand_registry import BrandRegistry, BrandRegistryUnavailable
from .commands import (
    CommandBatch,
    CommandResult,
    Redo,
    ReorderNode,
    RestoreRevision,
    SetNodeLock,
    SetPrice,
    SetStyle,
    SetText,
    TransformNode,
    Undo,
)
from .errors import (
    ApprovalConflictError,
    ApprovalDigestConflictError,
    ApprovalRequiredError,
    AssetInvalidError,
    IdempotencyConflictError,
    InvalidCommandError,
    LockedNodeError,
    NotFoundError,
    NothingToRedoError,
    NothingToUndoError,
    RevisionConflictError,
    StorageError,
)
from .font_profile import FontProfile
from .models import (
    MAX_ASSET_BYTES,
    MAX_ASSET_DIMENSION,
    MAX_ASSET_PIXELS,
    RENDERER_VERSION,
    AssetRef,
    BrandPolicy,
    BusinessFacts,
    DesignDocument,
    ImageNode,
    RectNode,
    TextLine,
    TextNode,
    VersionedDesignDocument,
    format_price_text,
)
from .native_preview_receipt import NativePreviewArtifact, NativePreviewReceipt
from .native_template_candidate import compose_native_template_candidate
from .pinned_template_source import verify_initial_geometry
from .proposals import EditProposalRequest, application_command
from .rendering import ALLOWED_FORMATS, DesignRenderError, render_svg
from .reviewer_auth import ReviewerContext
from .template_catalog import Catalog, CatalogError
from .templates import create_template
from .text_layout import split_text_chunks
from .versioned_edits import (
    MAX_VERSIONED_REVISIONS,
    VersionedEditResult,
    VersionedRevision,
    checked_versioned_batch,
    edit_binding,
    requested_title,
    title_node,
    validate_title_revision,
)

_DOCUMENT_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ASSET_FILE_SUFFIX = ".bin"
# A legacy executable refuses this version before its initialization writes.
_BRANDED_DB_VERSION = 2
_SCHEMA = """
CREATE TABLE IF NOT EXISTS design_agent_runs (
    request_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    base_revision INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('RUNNING','SUCCEEDED','FAILED','CANCELLED','UNKNOWN')),
    error_code TEXT,
    proposal_id TEXT,
    usage_json TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    FOREIGN KEY (document_id) REFERENCES designs(document_id)
);
CREATE INDEX IF NOT EXISTS design_agent_runs_order
    ON design_agent_runs(document_id, started_at DESC, request_id DESC);

CREATE TABLE IF NOT EXISTS design_edit_proposals (
    proposal_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    request_json TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    base_digest TEXT NOT NULL,
    candidate_digest TEXT NOT NULL,
    renderer_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (document_id, request_id),
    FOREIGN KEY (document_id) REFERENCES designs(document_id)
);

CREATE TABLE IF NOT EXISTS designs (
    document_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS designs_created_order ON designs(created_at DESC, document_id DESC);

-- The document-level authority is recorded only when the branded revision 1
-- is created. No ordinary command, restore or proposal may update it.
CREATE TABLE IF NOT EXISTS design_brand_bindings (
    document_id TEXT PRIMARY KEY,
    policy_json TEXT NOT NULL,
    FOREIGN KEY (document_id) REFERENCES designs(document_id)
);

CREATE TABLE IF NOT EXISTS revisions (
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    parent_revision INTEGER,
    document_json TEXT NOT NULL,
    command_id TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (document_id, revision),
    FOREIGN KEY (document_id) REFERENCES designs(document_id)
);

CREATE TABLE IF NOT EXISTS heads (
    document_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    undo_stack TEXT NOT NULL,
    redo_stack TEXT NOT NULL,
    FOREIGN KEY (document_id) REFERENCES designs(document_id)
);

CREATE TABLE IF NOT EXISTS commands (
    document_id TEXT NOT NULL,
    command_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    result_revision INTEGER NOT NULL,
    actor TEXT NOT NULL,
    request_json TEXT NOT NULL,
    source_texts_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (document_id, command_id),
    FOREIGN KEY (document_id) REFERENCES designs(document_id)
);

CREATE TABLE IF NOT EXISTS assets (
    document_id TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    media_type TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    PRIMARY KEY (document_id, asset_id),
    FOREIGN KEY (document_id) REFERENCES designs(document_id)
);

CREATE TABLE IF NOT EXISTS design_brief_links (
    document_id TEXT PRIMARY KEY,
    brief_run_id TEXT NOT NULL,
    confirmed_spec_digest TEXT NOT NULL,
    linked_revision INTEGER NOT NULL,
    linked_at TEXT NOT NULL,
    FOREIGN KEY (document_id, linked_revision) REFERENCES revisions(document_id, revision)
);

CREATE TABLE IF NOT EXISTS design_approvals (
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    approval_id TEXT NOT NULL,
    spec_digest TEXT NOT NULL,
    asset_manifest_digest TEXT NOT NULL,
    renderer_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (document_id, approval_id),
    UNIQUE (document_id, revision, renderer_version),
    FOREIGN KEY (document_id, revision) REFERENCES revisions(document_id, revision)
);

CREATE TABLE IF NOT EXISTS design_approval_attributions (
    document_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    policy_digest TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (document_id, approval_id),
    FOREIGN KEY (document_id, approval_id)
        REFERENCES design_approvals(document_id, approval_id)
);

-- Local single-writer operation journal. This is neither an immutable external
-- ledger nor independent proof that a particular OCR model ran.
CREATE TABLE IF NOT EXISTS design_ocr_runs (
    operation_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    approval_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    policy_digest TEXT NOT NULL,
    request_fingerprint TEXT NOT NULL,
    spec_digest TEXT NOT NULL,
    asset_manifest_digest TEXT NOT NULL,
    renderer_version TEXT NOT NULL,
    svg_sha256 TEXT NOT NULL,
    png_sha256 TEXT NOT NULL,
    rasterizer TEXT NOT NULL,
    model_profile_sha256 TEXT,
    status TEXT NOT NULL CHECK (
        status IN ('EXECUTING','EXECUTED','UNAVAILABLE','FAILED','UNKNOWN')
    ),
    observations_json TEXT,
    runtime_json TEXT,
    reason TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    FOREIGN KEY (document_id, revision) REFERENCES revisions(document_id, revision),
    FOREIGN KEY (document_id, approval_id)
        REFERENCES design_approvals(document_id, approval_id),
    CHECK (status <> 'EXECUTED' OR observations_json IS NOT NULL)
);

-- Opt-in local visual critique journal. The model's own claims are untrusted.
CREATE TABLE IF NOT EXISTS design_vlm_runs (
    operation_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    approval_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    policy_digest TEXT NOT NULL,
    request_fingerprint TEXT NOT NULL,
    spec_digest TEXT NOT NULL,
    asset_manifest_digest TEXT NOT NULL,
    renderer_version TEXT NOT NULL,
    svg_sha256 TEXT NOT NULL,
    png_sha256 TEXT NOT NULL,
    rasterizer TEXT NOT NULL,
    model_name TEXT NOT NULL,
    model_profile_sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('EXECUTING','EXECUTED','UNKNOWN')),
    findings_json TEXT,
    runtime_json TEXT,
    reason TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    FOREIGN KEY (document_id, revision) REFERENCES revisions(document_id, revision),
    FOREIGN KEY (document_id, approval_id)
        REFERENCES design_approvals(document_id, approval_id),
    CHECK (status <> 'EXECUTED' OR findings_json IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_design_ocr_runs_discovery
ON design_ocr_runs (document_id, revision, principal_id, policy_digest, operation_id);
CREATE INDEX IF NOT EXISTS idx_design_vlm_runs_discovery
ON design_vlm_runs (document_id, revision, principal_id, policy_digest, operation_id);

CREATE TABLE IF NOT EXISTS design_background_candidates (
    operation_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    approval_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    policy_digest TEXT NOT NULL,
    request_fingerprint TEXT NOT NULL,
    svg_sha256 TEXT NOT NULL,
    png_sha256 TEXT NOT NULL,
    mask_sha256 TEXT NOT NULL,
    model_name TEXT NOT NULL,
    rasterizer TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('EXECUTING','EXECUTED','UNKNOWN')),
    reason TEXT,
    candidate_png BLOB,
    candidate_sha256 TEXT,
    FOREIGN KEY (document_id, revision) REFERENCES revisions(document_id, revision),
    FOREIGN KEY (document_id, approval_id)
        REFERENCES design_approvals(document_id, approval_id),
    CHECK ((status = 'EXECUTED' AND candidate_png IS NOT NULL AND candidate_sha256 IS NOT NULL)
        OR (status <> 'EXECUTED' AND candidate_png IS NULL AND candidate_sha256 IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_background_candidates_document
ON design_background_candidates (document_id);

CREATE TABLE IF NOT EXISTS design_repair_sessions (
    session_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    policy_digest TEXT NOT NULL,
    max_rounds INTEGER NOT NULL CHECK (max_rounds BETWEEN 1 AND 3),
    runs_json TEXT NOT NULL,
    FOREIGN KEY (document_id) REFERENCES designs(document_id)
);
CREATE INDEX IF NOT EXISTS idx_design_repair_sessions_owner
ON design_repair_sessions (document_id, principal_id, policy_digest, session_id);

-- V3 candidates are isolated from the legacy designs/revisions/approvals path.
-- This additive store admits immutable revision-1 candidates only.
CREATE TABLE IF NOT EXISTS design_versioned_candidates (
    document_id TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL CHECK (schema_version = 3),
    revision INTEGER NOT NULL CHECK (revision = 1),
    template_id TEXT NOT NULL,
    template_version INTEGER NOT NULL CHECK (template_version >= 1),
    template_digest TEXT NOT NULL CHECK (length(template_digest) = 64),
    template_record BLOB NOT NULL,
    brand_id TEXT,
    brand_version INTEGER,
    brand_digest TEXT,
    spec_digest TEXT NOT NULL CHECK (length(spec_digest) = 64),
    asset_manifest_digest TEXT NOT NULL CHECK (length(asset_manifest_digest) = 64),
    document_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    preview_receipt_sha256 TEXT CHECK (length(preview_receipt_sha256) = 64),
    CHECK (
        (brand_id IS NULL AND brand_version IS NULL AND brand_digest IS NULL)
        OR
        (brand_id IS NOT NULL AND brand_version IS NOT NULL AND brand_digest IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_design_versioned_candidates_created
ON design_versioned_candidates(created_at DESC, document_id DESC);

CREATE TABLE IF NOT EXISTS design_versioned_candidate_assets (
    document_id TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    media_type TEXT NOT NULL CHECK (media_type IN ('image/png', 'image/jpeg', 'image/webp')),
    byte_size INTEGER NOT NULL CHECK (byte_size BETWEEN 1 AND 8388608),
    PRIMARY KEY (document_id, asset_id),
    FOREIGN KEY (document_id) REFERENCES design_versioned_candidates(document_id)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS design_versioned_candidate_previews (
    document_id TEXT PRIMARY KEY,
    preview_sha256 TEXT NOT NULL UNIQUE CHECK (length(preview_sha256) = 64),
    receipt_json TEXT NOT NULL,
    binding_sha256 TEXT NOT NULL CHECK (length(binding_sha256) = 64),
    png BLOB NOT NULL CHECK (length(png) BETWEEN 1 AND 25165824),
    FOREIGN KEY (document_id) REFERENCES design_versioned_candidates(document_id)
        ON DELETE CASCADE
);

-- Revision 1 and its confirmation stay immutable in the candidate tables.
CREATE TABLE IF NOT EXISTS design_versioned_edits (
    document_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision BETWEEN 2 AND 100),
    command_id TEXT NOT NULL,
    request_json TEXT NOT NULL,
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    parent_binding_sha256 TEXT NOT NULL CHECK (length(parent_binding_sha256) = 64),
    spec_digest TEXT NOT NULL CHECK (length(spec_digest) = 64),
    asset_manifest_digest TEXT NOT NULL CHECK (length(asset_manifest_digest) = 64),
    document_json TEXT NOT NULL,
    receipt_json TEXT NOT NULL,
    png BLOB NOT NULL CHECK (length(png) BETWEEN 1 AND 25165824),
    binding_sha256 TEXT NOT NULL CHECK (length(binding_sha256) = 64),
    created_at TEXT NOT NULL,
    PRIMARY KEY (document_id, revision),
    UNIQUE (document_id, command_id),
    FOREIGN KEY (document_id) REFERENCES design_versioned_candidates(document_id)
);
CREATE TABLE IF NOT EXISTS design_versioned_edit_heads (
    document_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL,
    binding_sha256 TEXT NOT NULL CHECK (length(binding_sha256) = 64),
    FOREIGN KEY (document_id, revision) REFERENCES design_versioned_edits(document_id, revision)
);

"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _valid_document_id(document_id: object) -> bool:
    return isinstance(document_id, str) and _DOCUMENT_ID_PATTERN.fullmatch(document_id) is not None


def _canonical_json(payload: object) -> str:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _request_payload(batch: CommandBatch) -> dict:
    dumped = batch.model_dump(mode="json")
    return {
        "actor": dumped["actor"],
        "expected_revision": dumped["expected_revision"],
        "operations": dumped["operations"],
    }


def _fingerprint(batch: CommandBatch) -> str:
    return hashlib.sha256(_canonical_json(_request_payload(batch)).encode("utf-8")).hexdigest()


def _source_texts(batch: CommandBatch) -> list[str]:
    return [
        operation.source_text for operation in batch.operations if isinstance(operation, SetPrice)
    ]


class DesignRepository:
    """A local, single-process design store with explicit paths."""

    def __init__(self, db_path: Path, asset_dir: Path) -> None:
        self.db_path = Path(db_path)
        self.asset_dir = Path(asset_dir)
        self._prepare_paths()
        self._initialize()

    # ------------------------------------------------------------------ paths

    def _prepare_paths(self) -> None:
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise StorageError() from None

        if self.asset_dir.is_symlink():
            raise AssetInvalidError()
        if self.asset_dir.exists() and not self.asset_dir.is_dir():
            raise AssetInvalidError()
        try:
            self.asset_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise AssetInvalidError() from None
        if self.asset_dir.is_symlink() or not self.asset_dir.is_dir():
            raise AssetInvalidError()

    # ------------------------------------------------------------- connections

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout = 10000")
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _write_transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            else:
                connection.execute("COMMIT")

    def _initialize(self) -> None:
        try:
            with self._connect() as connection:
                # Refuse unknown versions and mismatched v2 markers before
                # initialization DDL or abandoned-run recovery writes.
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                if version not in (0, _BRANDED_DB_VERSION):
                    raise StorageError("unsupported design database schema version")
                binding_table = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='design_brand_bindings'"
                ).fetchone()
                if version == _BRANDED_DB_VERSION:
                    if (
                        not binding_table
                        or connection.execute(
                            "SELECT 1 FROM design_brand_bindings b JOIN revisions r "
                            "ON r.document_id=b.document_id AND r.revision=1 LIMIT 1"
                        ).fetchone()
                        is None
                    ):
                        raise StorageError("invalid branded design database marker")
                elif (
                    binding_table
                    and connection.execute("SELECT 1 FROM design_brand_bindings LIMIT 1").fetchone()
                    is not None
                ):
                    raise StorageError("brand binding requires branded database version")
                connection.executescript(_SCHEMA)
                # Existing V3 rows have no proof of a confirmed preview. Do not
                # fabricate provenance for them during this additive migration.
                with_receipt = {
                    entry["name"]
                    for entry in connection.execute(
                        "PRAGMA table_info(design_versioned_candidates)"
                    )
                }
                if "preview_receipt_sha256" not in with_receipt:
                    connection.execute(
                        "ALTER TABLE design_versioned_candidates ADD COLUMN "
                        "preview_receipt_sha256 TEXT CHECK (length(preview_receipt_sha256) = 64)"
                    )
                connection.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_versioned_preview_receipt "
                    "ON design_versioned_candidates(preview_receipt_sha256)"
                )
                connection.execute(
                    """
                    UPDATE design_background_candidates
                    SET status = 'UNKNOWN', reason = 'RECOVERED_AFTER_RESTART'
                    WHERE status = 'EXECUTING'
                    """
                )
                # Existing local design databases predate the pinned-model
                # column. Keep old run records readable with NULL provenance;
                # all newly admitted runs must carry the profile digest.
                columns = {
                    entry["name"]
                    for entry in connection.execute("PRAGMA table_info(design_ocr_runs)")
                }
                if "model_profile_sha256" not in columns:
                    connection.execute(
                        "ALTER TABLE design_ocr_runs ADD COLUMN model_profile_sha256 TEXT"
                    )
                # DesignManager holds exclusive process ownership at this
                # point. Previous in-flight OCR is ambiguous after restart:
                # never replay it or promote it to a terminal success.
                connection.execute(
                    """
                    UPDATE design_ocr_runs
                    SET status = 'UNKNOWN',
                        observations_json = NULL,
                        runtime_json = NULL,
                        reason = 'RECOVERED_AFTER_RESTART',
                        finished_at = ?
                    WHERE status = 'EXECUTING'
                    """,
                    (_now(),),
                )
                # DesignManager owns the same lock here. Any visual model
                # request left EXECUTING after restart may already have run;
                # its result must remain UNKNOWN and must not be reinvoked.
                connection.execute(
                    """
                    UPDATE design_vlm_runs
                    SET status = 'UNKNOWN',
                        findings_json = NULL,
                        runtime_json = NULL,
                        reason = 'RECOVERED_AFTER_RESTART',
                        finished_at = ?
                    WHERE status = 'EXECUTING'
                    """,
                    (_now(),),
                )
        except sqlite3.Error:
            raise StorageError() from None

    # ------------------------------------------------------------------ assets

    def _asset_path(self, sha256: str) -> Path:
        return self.asset_dir / f"{sha256}{_ASSET_FILE_SUFFIX}"

    def _verify_regular_file(self, path: Path, *, expected_size: int | None = None) -> None:
        try:
            metadata = os.lstat(path)
        except OSError:
            raise AssetInvalidError() from None
        if not stat.S_ISREG(metadata.st_mode):
            raise AssetInvalidError()
        if expected_size is not None and metadata.st_size != expected_size:
            raise AssetInvalidError()

    def _contained_asset_path(self, path: Path) -> None:
        try:
            resolved_root = self.asset_dir.resolve(strict=True)
            resolved = path.resolve(strict=True)
        except OSError:
            raise AssetInvalidError() from None
        if resolved.parent != resolved_root:
            raise AssetInvalidError()

    def _read_published_asset(self, *, sha256: str, byte_size: int) -> bytes:
        path = self._asset_path(sha256)
        self._verify_regular_file(path, expected_size=byte_size)
        self._contained_asset_path(path)

        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(path, flags)
        except OSError:
            raise AssetInvalidError() from None
        try:
            with os.fdopen(descriptor, "rb") as handle:
                raw = handle.read(MAX_ASSET_BYTES + 1)
        except OSError:
            raise AssetInvalidError() from None

        if len(raw) > MAX_ASSET_BYTES or len(raw) != byte_size:
            raise AssetInvalidError()
        digest = hashlib.sha256(raw).hexdigest()
        if not hmac.compare_digest(digest, sha256):
            raise AssetInvalidError()
        return raw

    def _publish_asset(self, *, sha256: str, raw: bytes) -> None:
        final_path = self._asset_path(sha256)
        try:
            metadata = os.lstat(final_path)
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(metadata.st_mode):
                raise AssetInvalidError()
            self._read_published_asset(sha256=sha256, byte_size=len(raw))
            return

        temporary = self.asset_dir / f".tmp-{uuid.uuid4().hex}"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(temporary, flags, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())

            try:
                metadata = os.lstat(final_path)
            except FileNotFoundError:
                os.replace(temporary, final_path)
            else:
                if not stat.S_ISREG(metadata.st_mode):
                    raise AssetInvalidError()
                existing = self._read_published_asset(sha256=sha256, byte_size=len(raw))
                if not hmac.compare_digest(hashlib.sha256(existing).hexdigest(), sha256):
                    raise AssetInvalidError()
                temporary.unlink(missing_ok=True)
        except OSError:
            raise AssetInvalidError() from None
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _detect_media_type(raw: bytes) -> str:
        try:
            with Image.open(BytesIO(raw)) as image:
                image_format = image.format
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
            raise AssetInvalidError() from None
        media_type = ALLOWED_FORMATS.get(image_format or "")
        if media_type is None:
            raise AssetInvalidError()
        return media_type

    # ------------------------------------------------------------------ create

    def create(
        self,
        *,
        title: str,
        price: Decimal,
        product_bytes: bytes,
        cta: str | None = None,
        brand_policy: BrandPolicy | None = None,
    ) -> DesignDocument:
        """Persist a unique revision 1; brand_policy is server-owned, never client input."""

        if isinstance(product_bytes, (bytearray, memoryview)):
            raw = bytes(product_bytes)
        elif isinstance(product_bytes, bytes):
            raw = product_bytes
        else:
            raise AssetInvalidError()

        try:
            template = create_template(
                title=title,
                price=price,
                product_asset_id="product",
                cta=cta,
            )
        except (ValidationError, TypeError, ValueError):
            raise InvalidCommandError() from None

        try:
            render_svg(template, assets={"product": raw})
        except DesignRenderError:
            raise AssetInvalidError() from None

        digest = hashlib.sha256(raw).hexdigest()
        media_type = self._detect_media_type(raw)
        asset_ref = AssetRef(
            asset_id="product",
            sha256=digest,
            media_type=media_type,
            byte_size=len(raw),
        )

        payload = template.model_dump(mode="json")
        payload["document_id"] = f"doc_{uuid.uuid4().hex}"
        payload["asset_refs"] = [asset_ref.model_dump(mode="json")]
        try:
            document = DesignDocument.model_validate(payload)
            if brand_policy is not None:
                if not isinstance(brand_policy, BrandPolicy):
                    raise InvalidCommandError("BRAND_POLICY_REQUIRED")
                document = apply_brand_to_new_design(document, brand_policy)
        except BrandPolicyError as exc:
            raise InvalidCommandError(exc.code) from None
        except (ValidationError, TypeError, ValueError):
            raise InvalidCommandError() from None

        try:
            render_svg(document, assets={"product": raw})
        except DesignRenderError:
            raise AssetInvalidError() from None

        self._publish_asset(sha256=digest, raw=raw)

        created_at = _now()
        try:
            with self._write_transaction() as connection:
                connection.execute(
                    "INSERT INTO designs (document_id, created_at) VALUES (?, ?)",
                    (document.document_id, created_at),
                )
                if document.brand_policy is not None:
                    connection.execute(
                        "INSERT INTO design_brand_bindings (document_id, policy_json) VALUES (?, ?)",
                        (document.document_id, document.brand_policy.model_dump_json()),
                    )
                    connection.execute(f"PRAGMA user_version = {_BRANDED_DB_VERSION}")
                connection.execute(
                    """
                    INSERT INTO revisions
                        (document_id, revision, parent_revision, document_json, command_id, created_at)
                    VALUES (?, ?, NULL, ?, NULL, ?)
                    """,
                    (
                        document.document_id,
                        document.revision,
                        document.model_dump_json(),
                        created_at,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO heads (document_id, revision, undo_stack, redo_stack)
                    VALUES (?, ?, ?, ?)
                    """,
                    (document.document_id, document.revision, "[]", "[]"),
                )
                connection.execute(
                    """
                    INSERT INTO assets
                        (document_id, asset_id, sha256, media_type, byte_size)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        document.document_id,
                        asset_ref.asset_id,
                        asset_ref.sha256,
                        asset_ref.media_type,
                        asset_ref.byte_size,
                    ),
                )
        except sqlite3.Error:
            raise StorageError() from None

        return document

    @staticmethod
    def _validate_versioned_asset(raw: bytes, reference: AssetRef) -> str:
        if type(raw) is not bytes or not 1 <= len(raw) <= MAX_ASSET_BYTES:
            raise AssetInvalidError()
        digest = hashlib.sha256(raw).hexdigest()
        if (
            reference.sha256 is None
            or reference.byte_size != len(raw)
            or not hmac.compare_digest(reference.sha256, digest)
        ):
            raise AssetInvalidError()
        media_type = DesignRepository._detect_media_type(raw)
        if reference.media_type != media_type:
            raise AssetInvalidError()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(raw)) as image:
                    if getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) != 1:
                        raise AssetInvalidError()
                    width, height = image.size
                    if (
                        width < 1
                        or height < 1
                        or width > MAX_ASSET_DIMENSION
                        or height > MAX_ASSET_DIMENSION
                        or width * height > MAX_ASSET_PIXELS
                    ):
                        raise AssetInvalidError()
                    image.load()
        except AssetInvalidError:
            raise
        except (
            UnidentifiedImageError,
            OSError,
            SyntaxError,
            ValueError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ):
            raise AssetInvalidError() from None
        return digest

    def create_versioned_candidate(
        self,
        document: VersionedDesignDocument,
        *,
        catalog: Catalog,
        assets: dict[str, bytes],
        brand_registry: BrandRegistry | None = None,
        preview: NativePreviewArtifact | None = None,
    ) -> VersionedDesignDocument:
        """Persist an immutable V3 revision-1 candidate outside legacy approvals."""
        if type(document) is not VersionedDesignDocument or type(catalog) is not Catalog:
            raise InvalidCommandError("VERSIONED_CANDIDATE_INVALID")
        try:
            checked = VersionedDesignDocument.model_validate(document.model_dump(mode="python"))
            if checked.revision != 1:
                raise InvalidCommandError("VERSIONED_CANDIDATE_REVISION")
            record = catalog.resolve(checked.source.binding)
            template_record = catalog.export_record(checked.source.binding)
            verify_initial_geometry(checked, checked.source, catalog)
        except CatalogError:
            raise InvalidCommandError("TEMPLATE_BINDING_INVALID") from None
        except (ValidationError, TypeError, ValueError):
            raise InvalidCommandError("VERSIONED_CANDIDATE_INVALID") from None

        if checked.brand_policy is not None:
            if type(brand_registry) is not BrandRegistry:
                raise InvalidCommandError("BRAND_REGISTRY_REQUIRED")
            try:
                selected = brand_registry.resolve(checked.brand_policy.pin)
                if selected != checked.brand_policy:
                    raise InvalidCommandError("BRAND_BINDING_MISMATCH")
                validate_brand_document(checked, kit=selected.kit, pin=selected.pin)
            except BrandPolicyError as exc:
                raise InvalidCommandError(exc.code) from None
        elif brand_registry is not None and type(brand_registry) is not BrandRegistry:
            raise InvalidCommandError("BRAND_REGISTRY_INVALID")

        references = {reference.asset_id: reference for reference in checked.asset_refs}
        image_ids = {node.asset_id for node in checked.nodes if isinstance(node, ImageNode)}
        if (
            type(assets) is not dict
            or set(assets) != set(references)
            or set(references) != image_ids
        ):
            raise AssetInvalidError()
        digests = {
            asset_id: self._validate_versioned_asset(assets[asset_id], reference)
            for asset_id, reference in references.items()
        }

        if preview is not None:
            if type(preview) is not NativePreviewArtifact:
                raise InvalidCommandError("VERSIONED_PREVIEW_INVALID")
            try:
                preview.validate(checked)
            except (ValidationError, OSError, TypeError, ValueError):
                raise InvalidCommandError("VERSIONED_PREVIEW_INVALID") from None

        payload = checked.model_dump(mode="python")
        payload["document_id"] = f"doc_{uuid.uuid4().hex}"
        try:
            stored = VersionedDesignDocument.model_validate(payload)
            verify_initial_geometry(stored, stored.source, catalog)
            if stored.brand_policy is not None:
                selected = brand_registry.resolve(stored.brand_policy.pin)
                validate_brand_document(stored, kit=selected.kit, pin=selected.pin)
        except (ValidationError, CatalogError, BrandPolicyError, TypeError, ValueError):
            raise InvalidCommandError("VERSIONED_CANDIDATE_INVALID") from None

        spec_digest, asset_manifest_digest = snapshot_digests(stored)
        policy = stored.brand_policy
        created_at = _now()
        try:
            with self._write_transaction() as connection:
                # BEGIN IMMEDIATE spans lookup and insert: concurrent exact
                # confirmations cannot allocate two durable document IDs.
                if preview is not None:
                    matches = connection.execute(
                        """SELECT c.* FROM design_versioned_candidates c
                           LEFT JOIN design_versioned_candidate_previews p
                           ON p.document_id=c.document_id
                           WHERE c.preview_receipt_sha256=? OR p.preview_sha256=?""",
                        (preview.receipt.preview_sha256, preview.receipt.preview_sha256),
                    ).fetchall()
                    if len(matches) > 1:
                        raise StorageError("versioned preview identity collision")
                    if matches:
                        saved, evidence = self._decode_versioned_candidate(connection, matches[0])
                        expected = stored.model_copy(update={"document_id": saved.document_id})
                        if saved != expected or evidence != preview:
                            raise StorageError("versioned preview replay mismatch")
                        for asset_id, reference in references.items():
                            if (
                                self._read_published_asset(
                                    sha256=digests[asset_id], byte_size=reference.byte_size
                                )
                                != assets[asset_id]
                            ):
                                raise AssetInvalidError()
                        return saved
                # Publish before committing SQLite references. A failed first
                # transaction may leave only an unreferenced CAS file.
                for asset_id in references:
                    self._publish_asset(sha256=digests[asset_id], raw=assets[asset_id])
                collision = connection.execute(
                    """SELECT 1 FROM designs WHERE document_id=?
                       UNION ALL
                       SELECT 1 FROM design_versioned_candidates WHERE document_id=?
                       LIMIT 1""",
                    (stored.document_id, stored.document_id),
                ).fetchone()
                if collision is not None:
                    raise StorageError("versioned document identity collision")
                connection.execute(
                    """INSERT INTO design_versioned_candidates
                       (document_id, schema_version, revision, template_id,
                        template_version, template_digest, template_record,
                        brand_id, brand_version, brand_digest, spec_digest,
                        asset_manifest_digest, document_json, created_at,
                        preview_receipt_sha256)
                       VALUES (?, 3, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        stored.document_id,
                        record.binding.template_id,
                        record.binding.version,
                        record.binding.digest,
                        template_record,
                        policy.pin.brand_id if policy else None,
                        policy.pin.version if policy else None,
                        policy.pin.digest if policy else None,
                        spec_digest,
                        asset_manifest_digest,
                        stored.model_dump_json(),
                        created_at,
                        preview.receipt.preview_sha256 if preview else None,
                    ),
                )
                for asset_id, reference in references.items():
                    connection.execute(
                        """INSERT INTO design_versioned_candidate_assets
                           (document_id, asset_id, sha256, media_type, byte_size)
                           VALUES (?, ?, ?, ?, ?)""",
                        (
                            stored.document_id,
                            asset_id,
                            digests[asset_id],
                            reference.media_type,
                            reference.byte_size,
                        ),
                    )
                if preview is not None:
                    connection.execute(
                        """INSERT INTO design_versioned_candidate_previews
                           (document_id, preview_sha256, receipt_json, binding_sha256, png)
                           VALUES (?, ?, ?, ?, ?)""",
                        (
                            stored.document_id,
                            preview.receipt.preview_sha256,
                            preview.receipt.model_dump_json(),
                            preview.binding_digest(stored),
                            preview.png,
                        ),
                    )
        except sqlite3.Error:
            raise StorageError() from None
        return stored

    def list_designs(self, limit: int = 20, cursor: str | None = None) -> dict:
        """Read a bounded page of current summaries in stable creation order."""
        if type(limit) is not int or not 1 <= limit <= 50:
            raise InvalidCommandError("limit must be between 1 and 50")
        if cursor is not None and not _valid_document_id(cursor):
            raise InvalidCommandError("invalid design cursor")
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                if cursor is not None:
                    anchor = connection.execute(
                        "SELECT created_at FROM designs WHERE document_id=?", (cursor,)
                    ).fetchone()
                    if anchor is None:
                        raise InvalidCommandError("unknown design cursor")
                    rows = connection.execute(
                        """SELECT d.document_id, d.created_at, r.created_at AS updated_at,
                                  r.document_json, r.revision
                           FROM designs d JOIN heads h ON h.document_id=d.document_id
                           JOIN revisions r ON r.document_id=h.document_id AND r.revision=h.revision
                           WHERE (d.created_at, d.document_id) < (?, ?)
                           ORDER BY d.created_at DESC, d.document_id DESC LIMIT ?""",
                        (anchor["created_at"], cursor, limit + 1),
                    ).fetchall()
                else:
                    rows = connection.execute(
                        """SELECT d.document_id, d.created_at, r.created_at AS updated_at,
                                  r.document_json, r.revision
                           FROM designs d JOIN heads h ON h.document_id=d.document_id
                           JOIN revisions r ON r.document_id=h.document_id AND r.revision=h.revision
                           ORDER BY d.created_at DESC, d.document_id DESC LIMIT ?""",
                        (limit + 1,),
                    ).fetchall()
                items = []
                for row in rows[:limit]:
                    document = self._decode_snapshot(
                        connection, row["document_json"], row["document_id"], row["revision"]
                    )
                    title = next(node for node in document.nodes if node.role == "title")
                    items.append(
                        {
                            "document_id": document.document_id,
                            "revision": document.revision,
                            "title": "".join(line.text for line in title.lines),
                            "created_at": row["created_at"],
                            "updated_at": row["updated_at"],
                        }
                    )
                return {
                    "designs": items,
                    "next_cursor": items[-1]["document_id"] if len(rows) > limit else None,
                }
        except (sqlite3.Error, ValidationError, StopIteration, AttributeError):
            raise StorageError() from None

    def list_revisions(self, document_id: str, limit: int = 20, cursor: int | None = None) -> dict:
        """List bounded immutable revisions with a snapshot-consistent current head."""
        if not _valid_document_id(document_id):
            raise NotFoundError()
        if type(limit) is not int or not 1 <= limit <= 50:
            raise InvalidCommandError("limit must be between 1 and 50")
        if cursor is not None and (type(cursor) is not int or cursor < 1):
            raise InvalidCommandError("invalid revision cursor")
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                head = connection.execute(
                    "SELECT revision FROM heads WHERE document_id=?", (document_id,)
                ).fetchone()
                if head is None:
                    raise NotFoundError()
                if cursor is not None and cursor > head["revision"]:
                    raise InvalidCommandError("unknown revision cursor")
                rows = connection.execute(
                    """SELECT r.revision, r.parent_revision, r.created_at, r.document_json, c.request_json
                       FROM revisions r LEFT JOIN commands c
                         ON c.document_id=r.document_id AND c.command_id=r.command_id
                       WHERE r.document_id=? AND r.revision < ?
                       ORDER BY r.revision DESC LIMIT ?""",
                    (
                        document_id,
                        cursor if cursor is not None else head["revision"] + 1,
                        limit + 1,
                    ),
                ).fetchall()
                items = []
                for row in rows[:limit]:
                    document = self._decode_snapshot(
                        connection, row["document_json"], document_id, row["revision"]
                    )
                    title = next(node for node in document.nodes if node.role == "title")
                    operations = (
                        [op["op"] for op in json.loads(row["request_json"])["operations"]]
                        if row["request_json"]
                        else ["create"]
                    )
                    if row["revision"] != 1 and row["request_json"] is None:
                        raise StorageError()
                    items.append(
                        {
                            "revision": row["revision"],
                            "parent_revision": row["parent_revision"],
                            "created_at": row["created_at"],
                            "title": "".join(line.text for line in title.lines),
                            "operations": operations,
                        }
                    )
                return {
                    "document_id": document_id,
                    "current_revision": head["revision"],
                    "revisions": items,
                    "next_cursor": items[-1]["revision"] if len(rows) > limit else None,
                }
        except (
            sqlite3.Error,
            ValidationError,
            ValueError,
            KeyError,
            StopIteration,
            AttributeError,
        ):
            raise StorageError() from None

    # --------------------------------------------------------------------- get

    def get(self, document_id: str, revision: int | None = None) -> DesignDocument:
        """Read the latest or one exact historical revision; never fall back."""

        if not _valid_document_id(document_id):
            raise NotFoundError()
        if revision is not None and (type(revision) is not int or revision < 1):
            raise NotFoundError()

        if revision is None:
            query = """
                SELECT revisions.document_json, revisions.revision
                FROM heads
                JOIN revisions
                  ON revisions.document_id = heads.document_id
                 AND revisions.revision = heads.revision
                WHERE heads.document_id = ?
            """
            parameters: tuple[object, ...] = (document_id,)
        else:
            query = """
                SELECT document_json, revision
                FROM revisions
                WHERE document_id = ? AND revision = ?
            """
            parameters = (document_id, revision)

        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                row = connection.execute(query, parameters).fetchone()
                if row is None:
                    raise NotFoundError()
                return self._decode_snapshot(
                    connection, row["document_json"], document_id, row["revision"]
                )
        except sqlite3.Error:
            raise StorageError() from None

    # ------------------------------------------------------------------- reads

    def get_versioned_candidate(self, document_id: str) -> VersionedDesignDocument:
        """Read and revalidate one immutable V3 candidate; no legacy fallback."""
        document, _ = self._read_versioned_candidate(document_id)
        return document

    def read_versioned_candidate_preview(self, document_id: str) -> NativePreviewArtifact:
        """Return original verified PNG and provenance, never regenerate or approve."""
        document, preview = self._read_versioned_candidate(document_id)
        if preview is None:
            raise NotFoundError("versioned candidate has no confirmed preview")
        for reference in document.asset_refs:
            raw = self._read_published_asset(sha256=reference.sha256, byte_size=reference.byte_size)
            self._validate_versioned_asset(raw, reference)
        return preview

    def _read_versioned_candidate(
        self, document_id: str
    ) -> tuple[VersionedDesignDocument, NativePreviewArtifact | None]:
        if not _valid_document_id(document_id):
            raise NotFoundError()
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                row = connection.execute(
                    "SELECT * FROM design_versioned_candidates WHERE document_id=?",
                    (document_id,),
                ).fetchone()
                if row is None:
                    raise NotFoundError()
                return self._decode_versioned_candidate(connection, row)
        except sqlite3.Error:
            raise StorageError() from None

    def _decode_versioned_candidate(
        self, connection: sqlite3.Connection, row: sqlite3.Row
    ) -> tuple[VersionedDesignDocument, NativePreviewArtifact | None]:
        document_id = row["document_id"]
        try:
            document = VersionedDesignDocument.model_validate_json(row["document_json"])
            if (
                document.document_id != document_id
                or document.revision != row["revision"]
                or row["schema_version"] != 3
            ):
                raise StorageError("versioned candidate identity mismatch")
            binding = document.source.binding
            if (
                row["template_id"] != binding.template_id
                or row["template_version"] != binding.version
                or not hmac.compare_digest(row["template_digest"], binding.digest)
                or type(row["template_record"]) is not bytes
            ):
                raise StorageError("versioned template anchor mismatch")
            pinned_catalog = Catalog(((binding, row["template_record"]),))
            verify_initial_geometry(document, document.source, pinned_catalog)

            policy = document.brand_policy
            stored_brand = (row["brand_id"], row["brand_version"], row["brand_digest"])
            expected_brand = (
                (policy.pin.brand_id, policy.pin.version, policy.pin.digest)
                if policy is not None
                else (None, None, None)
            )
            if stored_brand != expected_brand:
                raise StorageError("versioned brand anchor mismatch")
            if policy is not None:
                validate_brand_document(document, kit=policy.kit, pin=policy.pin)

            spec_digest, asset_manifest_digest = snapshot_digests(document)
            if not hmac.compare_digest(row["spec_digest"], spec_digest) or not hmac.compare_digest(
                row["asset_manifest_digest"], asset_manifest_digest
            ):
                raise StorageError("versioned snapshot digest mismatch")

            asset_rows = connection.execute(
                """SELECT asset_id, sha256, media_type, byte_size
                   FROM design_versioned_candidate_assets WHERE document_id=?""",
                (document_id,),
            ).fetchall()
            indexed = {
                item["asset_id"]: (item["sha256"], item["media_type"], item["byte_size"])
                for item in asset_rows
            }
            expected_assets = {
                item.asset_id: (item.sha256, item.media_type, item.byte_size)
                for item in document.asset_refs
            }
            if indexed != expected_assets:
                raise StorageError("versioned asset index mismatch")
            evidence = self._decode_versioned_preview(connection, row, document)
            return document, evidence
        except (ValidationError, CatalogError, BrandPolicyError, TypeError, ValueError):
            raise StorageError("invalid versioned candidate snapshot") from None

    def _decode_versioned_preview(
        self, connection: sqlite3.Connection, row: sqlite3.Row, document: VersionedDesignDocument
    ) -> NativePreviewArtifact | None:
        item = connection.execute(
            "SELECT * FROM design_versioned_candidate_previews WHERE document_id=?",
            (document.document_id,),
        ).fetchone()
        marker = row["preview_receipt_sha256"]
        if marker is None and item is None:
            return None
        if marker is None or item is None:
            raise StorageError("versioned preview anchor missing")
        try:
            receipt = NativePreviewReceipt.model_validate_json(item["receipt_json"])
            artifact = NativePreviewArtifact(receipt, item["png"])
            artifact.validate(document)
            if (
                not hmac.compare_digest(marker, receipt.preview_sha256)
                or not hmac.compare_digest(item["preview_sha256"], receipt.preview_sha256)
                or not hmac.compare_digest(
                    item["binding_sha256"], artifact.binding_digest(document)
                )
            ):
                raise ValueError("versioned preview binding mismatch")
        except (ValidationError, OSError, TypeError, ValueError):
            raise StorageError("invalid versioned preview evidence") from None
        return artifact

    # --------------------------------------------------------- V3 copy/history

    def _versioned_edit_context(
        self, connection: sqlite3.Connection, document_id: str
    ) -> tuple[VersionedRevision, Catalog, bytes, int]:
        row = connection.execute(
            "SELECT * FROM design_versioned_candidates WHERE document_id=?", (document_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError()
        document, preview = self._decode_versioned_candidate(connection, row)
        if preview is None:
            raise InvalidCommandError("VERSIONED_PREVIEW_REQUIRED")
        catalog = Catalog(((document.source.binding, row["template_record"]),))
        reference = document.asset_refs[0]
        raw = self._read_published_asset(sha256=reference.sha256, byte_size=reference.byte_size)
        self._validate_versioned_asset(raw, reference)
        root = VersionedRevision(document, preview, preview.binding_digest(document))
        head = connection.execute(
            "SELECT * FROM design_versioned_edit_heads WHERE document_id=?", (document_id,)
        ).fetchone()
        # Verify the bounded parent-link chain without loading every historic
        # PNG BLOB. Each requested/committed snapshot is checked independently.
        links = connection.execute(
            """SELECT revision, parent_binding_sha256, binding_sha256
               FROM design_versioned_edits WHERE document_id=? ORDER BY revision""",
            (document_id,),
        ).fetchall()
        if head is None:
            if links:
                raise StorageError("versioned edit head missing")
            return root, catalog, raw, 1
        revision = head["revision"]
        if (
            type(revision) is not int
            or not 2 <= revision <= MAX_VERSIONED_REVISIONS
            or len(links) != revision - 1
        ):
            raise StorageError("versioned revision history is incomplete")
        parent = root.binding_sha256
        for number, link in enumerate(links, start=2):
            if link["revision"] != number or link["parent_binding_sha256"] != parent:
                raise StorageError("versioned revision parent chain mismatch")
            parent = link["binding_sha256"]
        if parent != head["binding_sha256"]:
            raise StorageError("versioned edit head binding mismatch")
        return root, catalog, raw, revision

    @staticmethod
    def _versioned_edit_row(connection: sqlite3.Connection, document_id: str, revision: int):
        return connection.execute(
            "SELECT * FROM design_versioned_edits WHERE document_id=? AND revision=?",
            (document_id, revision),
        ).fetchone()

    def _load_versioned_revision(
        self,
        connection: sqlite3.Connection,
        root: VersionedRevision,
        catalog: Catalog,
        revision: int,
    ) -> VersionedRevision:
        if revision == 1:
            return root
        document_id = root.document.document_id
        row = self._versioned_edit_row(connection, document_id, revision)
        if row is None:
            raise StorageError("versioned revision missing")
        try:
            batch = checked_versioned_batch(CommandBatch.model_validate_json(row["request_json"]))
            document = VersionedDesignDocument.model_validate_json(row["document_json"])
            receipt = NativePreviewReceipt.model_validate_json(row["receipt_json"])
            preview = NativePreviewArtifact(receipt, row["png"])
            if (
                document.document_id != document_id
                or document.revision != revision
                or batch.command_id != row["command_id"]
                or batch.expected_revision != revision - 1
                or _fingerprint(batch) != row["fingerprint"]
                or snapshot_digests(document) != (row["spec_digest"], row["asset_manifest_digest"])
                or receipt.font != root.preview.receipt.font
            ):
                raise ValueError("versioned revision snapshot mismatch")
            validate_title_revision(root.document, document, catalog)
            preview.validate(document)
            parent = root.binding_sha256
            if revision > 2:
                previous = connection.execute(
                    """SELECT binding_sha256 FROM design_versioned_edits
                       WHERE document_id=? AND revision=?""",
                    (document_id, revision - 1),
                ).fetchone()
                if previous is None:
                    raise ValueError("versioned parent missing")
                parent = previous["binding_sha256"]
            if (
                row["parent_binding_sha256"] != parent
                or edit_binding(document, preview, parent, batch) != row["binding_sha256"]
            ):
                raise ValueError("versioned revision binding mismatch")
            operation = batch.operations[0]
            restored_from = None
            if isinstance(operation, SetText):
                if requested_title(root.document, operation) != title_node(document).plain_text:
                    raise ValueError("versioned command result mismatch")
            else:
                restored_from = operation.revision
                if not 1 <= restored_from < revision - 1:
                    raise ValueError("versioned restore target mismatch")
                if restored_from == 1:
                    target_document, target_preview = root.document, root.preview
                else:
                    target = self._versioned_edit_row(connection, document_id, restored_from)
                    if target is None:
                        raise ValueError("versioned restore target missing")
                    target_document = VersionedDesignDocument.model_validate_json(
                        target["document_json"]
                    )
                    target_preview = NativePreviewArtifact(
                        NativePreviewReceipt.model_validate_json(target["receipt_json"]),
                        target["png"],
                    )
                if (
                    target_document.revision != restored_from
                    or target_document.model_copy(update={"revision": revision}) != document
                    or target_preview != preview
                ):
                    raise ValueError("versioned restoration mismatch")
            return VersionedRevision(
                document, preview, row["binding_sha256"], batch.command_id, restored_from
            )
        except (
            ValidationError,
            ValueError,
            TypeError,
            OSError,
            CatalogError,
            BrandPolicyError,
            InvalidCommandError,
            LockedNodeError,
        ):
            raise StorageError("invalid versioned edit snapshot") from None

    def get_versioned_revision(
        self, document_id: str, revision: int | None = None
    ) -> VersionedRevision:
        """Return latest or exact historical V3 snapshot and candidate PNG evidence."""
        if not _valid_document_id(document_id) or (
            revision is not None and (type(revision) is not int or revision < 1)
        ):
            raise NotFoundError()
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                root, catalog, _, head = self._versioned_edit_context(connection, document_id)
                if revision is not None and revision > head:
                    raise NotFoundError()
                return self._load_versioned_revision(connection, root, catalog, revision or head)
        except sqlite3.Error:
            raise StorageError() from None

    def list_versioned_revisions(
        self, document_id: str, *, limit: int = 20, cursor: int | None = None
    ) -> dict:
        """List verified receipt-bound history in one bounded read transaction."""
        if not _valid_document_id(document_id):
            raise NotFoundError()
        if type(limit) is not int or not 1 <= limit <= 50:
            raise InvalidCommandError("limit must be between 1 and 50")
        if cursor is not None and (
            type(cursor) is not int or not 1 <= cursor <= MAX_VERSIONED_REVISIONS
        ):
            raise InvalidCommandError("invalid versioned revision cursor")
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                root, catalog, _, head = self._versioned_edit_context(connection, document_id)
                if cursor is not None and cursor > head:
                    raise InvalidCommandError("unknown versioned revision cursor")
                start = head if cursor is None else cursor - 1
                revisions = []
                for number in range(start, max(0, start - limit), -1):
                    revision = self._load_versioned_revision(connection, root, catalog, number)
                    spec_digest, asset_manifest_digest = snapshot_digests(revision.document)
                    revisions.append(
                        {
                            "revision": number,
                            "title": title_node(revision.document).plain_text,
                            "spec_digest": spec_digest,
                            "asset_manifest_digest": asset_manifest_digest,
                            "binding_sha256": revision.binding_sha256,
                        }
                    )
                return {
                    "document_id": document_id,
                    "head_revision": head,
                    "revisions": revisions,
                    "next_cursor": start - limit + 1 if start > limit else None,
                }
        except sqlite3.Error:
            raise StorageError() from None

    def _versioned_command_context(
        self,
        connection: sqlite3.Connection,
        document_id: str,
        batch: CommandBatch,
        fingerprint: str,
        profile: FontProfile | None,
        brand_registry: BrandRegistry | None,
    ) -> VersionedEditResult | tuple[VersionedRevision, Catalog, bytes, VersionedRevision]:
        root, catalog, product, head = self._versioned_edit_context(connection, document_id)
        existing = connection.execute(
            """SELECT fingerprint, revision FROM design_versioned_edits
               WHERE document_id=? AND command_id=?""",
            (document_id, batch.command_id),
        ).fetchone()
        if existing is not None:
            if existing["fingerprint"] != fingerprint:
                raise IdempotencyConflictError()
            return VersionedEditResult(
                self._load_versioned_revision(connection, root, catalog, existing["revision"]),
                True,
            )
        if batch.expected_revision != head:
            raise RevisionConflictError()
        if head >= MAX_VERSIONED_REVISIONS:
            raise InvalidCommandError("VERSIONED_HISTORY_LIMIT")
        if profile is None:
            raise InvalidCommandError(
                "brand preview unavailable", code="BRAND_PREVIEW_UNAVAILABLE"
            )
        if brand_registry is None:
            raise BrandRegistryUnavailable()
        policy = root.document.brand_policy
        if (
            type(profile) is not FontProfile
            or profile.fingerprint != root.preview.receipt.font.fingerprint
            or type(brand_registry) is not BrandRegistry
            or brand_registry.resolve(policy.pin) != policy
        ):
            raise InvalidCommandError("VERSIONED_EDIT_PROFILE_CHANGED")
        current = self._load_versioned_revision(connection, root, catalog, head)
        return root, catalog, product, current

    def apply_versioned_commands(
        self,
        document_id: str,
        batch: CommandBatch,
        *,
        profile: FontProfile | None,
        brand_registry: BrandRegistry | None,
    ) -> VersionedEditResult:
        """Trusted local copy/restore; only the final authoritative append holds a write lock."""
        if not _valid_document_id(document_id):
            raise NotFoundError()
        batch = checked_versioned_batch(batch)
        fingerprint = _fingerprint(batch)
        operation = batch.operations[0]
        prepared = None
        try:
            if isinstance(operation, SetText):
                # Snapshot first, close the read connection before CPU rendering.
                with self._connect() as connection:
                    connection.execute("BEGIN")
                    snapshot = self._versioned_command_context(
                        connection, document_id, batch, fingerprint, profile, brand_registry
                    )
                    if isinstance(snapshot, VersionedEditResult):
                        return snapshot
                root, catalog, product, current = snapshot
                text = requested_title(current.document, operation)
                if text == title_node(current.document).plain_text:
                    raise InvalidCommandError("VERSIONED_NO_CHANGE")
                cta = next(
                    (node.plain_text for node in root.document.nodes if node.role == "cta"),
                    None,
                )
                candidate = compose_native_template_candidate(
                    catalog,
                    root.document.source.binding,
                    title=text,
                    price=root.document.facts.price,
                    product=product,
                    profile=profile,
                    registry=brand_registry,
                    brand_pin=root.document.brand_policy.pin,
                    cta=cta,
                )
                document = candidate.document.model_copy(
                    update={"document_id": document_id, "revision": batch.expected_revision + 1}
                )
                preview = NativePreviewArtifact.from_candidate(candidate, profile)
                prepared = (root, catalog, product, current, document, preview)

            with self._write_transaction() as connection:
                # Repeat every authoritative check, including replay before CAS.
                context = self._versioned_command_context(
                    connection, document_id, batch, fingerprint, profile, brand_registry
                )
                if isinstance(context, VersionedEditResult):
                    return context
                root, catalog, product, current = context
                head = current.document.revision
                policy = root.document.brand_policy
                restored_from = None
                if prepared is not None:
                    old_root, old_catalog, old_product, old_current, document, preview = prepared
                    pin = root.document.source.binding
                    if (
                        root != old_root
                        or current != old_current
                        or product != old_product
                        or catalog.export_record(pin) != old_catalog.export_record(pin)
                    ):
                        raise RevisionConflictError()
                else:
                    restored_from = operation.revision
                    if not 1 <= restored_from < head:
                        raise InvalidCommandError("VERSIONED_RESTORE_TARGET_INVALID")
                    target = self._load_versioned_revision(connection, root, catalog, restored_from)
                    document = target.document.model_copy(update={"revision": head + 1})
                    preview = target.preview
                try:
                    validate_title_revision(root.document, document, catalog)
                    validate_brand_transition(
                        current.document, document, kit=policy.kit, pin=policy.pin
                    )
                    preview.validate(document)
                except (
                    ValidationError,
                    ValueError,
                    TypeError,
                    OSError,
                    CatalogError,
                    BrandPolicyError,
                ):
                    raise InvalidCommandError("VERSIONED_EDIT_INVALID") from None
                spec, assets = snapshot_digests(document)
                binding = edit_binding(document, preview, current.binding_sha256, batch)
                connection.execute(
                    """INSERT INTO design_versioned_edits
                       (document_id, revision, command_id, request_json, fingerprint,
                        parent_binding_sha256, spec_digest, asset_manifest_digest, document_json,
                        receipt_json, png, binding_sha256, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        document_id,
                        document.revision,
                        batch.command_id,
                        batch.model_dump_json(),
                        fingerprint,
                        current.binding_sha256,
                        spec,
                        assets,
                        document.model_dump_json(),
                        preview.receipt.model_dump_json(),
                        preview.png,
                        binding,
                        _now(),
                    ),
                )
                connection.execute(
                    """INSERT INTO design_versioned_edit_heads (document_id, revision, binding_sha256)
                       VALUES (?, ?, ?) ON CONFLICT(document_id) DO UPDATE SET
                       revision=excluded.revision, binding_sha256=excluded.binding_sha256""",
                    (document_id, document.revision, binding),
                )
                return VersionedEditResult(
                    VersionedRevision(document, preview, binding, batch.command_id, restored_from),
                    False,
                )
        except sqlite3.Error:
            raise StorageError() from None

    def read_versioned_candidate_assets(
        self, document: VersionedDesignDocument
    ) -> dict[str, bytes]:
        """Read candidate bytes only when snapshot and content-addressed index agree."""
        if type(document) is not VersionedDesignDocument:
            raise AssetInvalidError()
        stored = self.get_versioned_candidate(document.document_id)
        if stored != document:
            raise StorageError("versioned candidate changed")
        try:
            with self._connect() as connection:
                rows = connection.execute(
                    """SELECT asset_id, sha256, media_type, byte_size
                       FROM design_versioned_candidate_assets WHERE document_id=?""",
                    (document.document_id,),
                ).fetchall()
        except sqlite3.Error:
            raise StorageError() from None
        result = {}
        for row in rows:
            raw = self._read_published_asset(sha256=row["sha256"], byte_size=row["byte_size"])
            reference = next(
                (item for item in document.asset_refs if item.asset_id == row["asset_id"]),
                None,
            )
            if reference is None or reference.media_type != row["media_type"]:
                raise AssetInvalidError()
            self._validate_versioned_asset(raw, reference)
            result[row["asset_id"]] = raw
        if set(result) != {item.asset_id for item in document.asset_refs}:
            raise AssetInvalidError()
        return result

    def read_assets(self, document: DesignDocument) -> dict[str, bytes]:
        """Read only indexed assets and verify size, full hash and real format."""

        if not _valid_document_id(document.document_id):
            raise NotFoundError()

        try:
            with self._connect() as connection:
                rows = connection.execute(
                    """
                    SELECT asset_id, sha256, media_type, byte_size
                    FROM assets
                    WHERE document_id = ?
                    """,
                    (document.document_id,),
                ).fetchall()
        except sqlite3.Error:
            raise StorageError() from None

        index = {row["asset_id"]: row for row in rows}
        assets: dict[str, bytes] = {}
        for ref in document.asset_refs:
            if ref.sha256 is None or ref.media_type is None or ref.byte_size is None:
                raise AssetInvalidError()
            row = index.get(ref.asset_id)
            if row is None:
                raise AssetInvalidError()
            if not hmac.compare_digest(row["sha256"], ref.sha256):
                raise AssetInvalidError()
            if row["media_type"] != ref.media_type or row["byte_size"] != ref.byte_size:
                raise AssetInvalidError()
            assets[ref.asset_id] = self._read_published_asset(
                sha256=ref.sha256,
                byte_size=ref.byte_size,
            )

        try:
            render_svg(document, assets=assets)
        except DesignRenderError:
            raise AssetInvalidError() from None
        return assets

    # -------------------------------------------------------- Brief provenance

    def bind_brief_run(
        self,
        document_id: str,
        *,
        run_id: str,
        confirmed_spec_digest: str,
        confirmed_title: str,
        confirmed_price: Decimal,
        confirmed_cta: str | None = None,
    ) -> dict:
        """Bind a validated approved Brief snapshot to an existing design.

        The caller must validate the authoritative Brief checkpoint first.
        This stores provenance only; it never grants export or approval rights.
        """
        if (
            not isinstance(run_id, str)
            or not re.fullmatch(r"[a-f0-9]{32}", run_id)
            or not isinstance(confirmed_spec_digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", confirmed_spec_digest)
        ):
            raise InvalidCommandError()
        try:
            with self._write_transaction() as connection:
                document, _, _ = self._approval_snapshot(connection, document_id)
                existing = connection.execute(
                    """
                    SELECT brief_run_id, confirmed_spec_digest, linked_revision, linked_at
                    FROM design_brief_links WHERE document_id = ?
                    """,
                    (document_id,),
                ).fetchone()
                if existing is not None:
                    if (
                        existing["brief_run_id"] != run_id
                        or existing["confirmed_spec_digest"] != confirmed_spec_digest
                    ):
                        raise IdempotencyConflictError()
                    return {
                        "document_id": document_id,
                        "brief_run_id": run_id,
                        "confirmed_spec_digest": confirmed_spec_digest,
                        "linked_revision": existing["linked_revision"],
                        "linked_at": existing["linked_at"],
                        "replayed": True,
                    }
                if document.revision != 1:
                    raise RevisionConflictError()
                title_nodes = [
                    node
                    for node in document.nodes
                    if isinstance(node, TextNode) and node.role == "title"
                ]
                if (
                    len(title_nodes) != 1
                    or title_nodes[0].plain_text != confirmed_title
                    or document.facts.price != confirmed_price
                ):
                    raise InvalidCommandError()
                if confirmed_cta is not None:
                    cta_nodes = [
                        node
                        for node in document.nodes
                        if isinstance(node, TextNode) and node.role == "cta"
                    ]
                    if cta_nodes and cta_nodes[0].plain_text != confirmed_cta:
                        raise InvalidCommandError()
                linked_at = _now()
                connection.execute(
                    """
                    INSERT INTO design_brief_links
                        (document_id, brief_run_id, confirmed_spec_digest,
                         linked_revision, linked_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (document_id, run_id, confirmed_spec_digest, 1, linked_at),
                )
                return {
                    "document_id": document_id,
                    "brief_run_id": run_id,
                    "confirmed_spec_digest": confirmed_spec_digest,
                    "linked_revision": 1,
                    "linked_at": linked_at,
                    "replayed": False,
                }
        except sqlite3.Error:
            raise StorageError() from None

    def brief_link(self, document_id: str) -> dict | None:
        """Return stored provenance, not a live checkpoint authorization."""
        if not _valid_document_id(document_id):
            raise NotFoundError()
        try:
            with self._connect() as connection:
                if (
                    connection.execute(
                        "SELECT 1 FROM designs WHERE document_id = ?", (document_id,)
                    ).fetchone()
                    is None
                ):
                    raise NotFoundError()
                row = connection.execute(
                    """
                    SELECT brief_run_id, confirmed_spec_digest, linked_revision, linked_at
                    FROM design_brief_links WHERE document_id = ?
                    """,
                    (document_id,),
                ).fetchone()
                return (
                    {
                        "document_id": document_id,
                        "brief_run_id": row["brief_run_id"],
                        "confirmed_spec_digest": row["confirmed_spec_digest"],
                        "linked_revision": row["linked_revision"],
                        "linked_at": row["linked_at"],
                    }
                    if row is not None
                    else None
                )
        except sqlite3.Error:
            raise StorageError() from None

    # -------------------------------------------------------- local approvals

    def _approval_snapshot(
        self, connection: sqlite3.Connection, document_id: str
    ) -> tuple[DesignDocument, str, str]:
        if not _valid_document_id(document_id):
            raise NotFoundError()
        row = connection.execute(
            "SELECT revision FROM heads WHERE document_id = ?", (document_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError()
        document = self._load_revision(connection, document_id, row["revision"])
        spec_digest, asset_digest = snapshot_digests(document)
        return document, spec_digest, asset_digest

    @staticmethod
    def _approval_record(
        connection: sqlite3.Connection, document_id: str, revision: int
    ) -> sqlite3.Row | None:
        return connection.execute(
            """
            SELECT approval_id, spec_digest, asset_manifest_digest,
                   renderer_version, created_at
            FROM design_approvals
            WHERE document_id = ? AND revision = ? AND renderer_version = ?
            """,
            (document_id, revision, RENDERER_VERSION),
        ).fetchone()

    @staticmethod
    def _approval_matches(record: sqlite3.Row, spec_digest: str, asset_digest: str) -> bool:
        return (
            hmac.compare_digest(record["spec_digest"], spec_digest)
            and hmac.compare_digest(record["asset_manifest_digest"], asset_digest)
            and hmac.compare_digest(record["renderer_version"], RENDERER_VERSION)
        )

    def approval_target(self, document_id: str) -> dict:
        """Expose current immutable digests; historical approvals never carry forward."""
        try:
            with self._write_transaction() as connection:
                document, spec_digest, asset_digest = self._approval_snapshot(
                    connection, document_id
                )
                record = self._approval_record(connection, document_id, document.revision)
                approved = record is not None and self._approval_matches(
                    record, spec_digest, asset_digest
                )
                if approved:
                    # Do not advertise export-readiness if indexed bytes are corrupt.
                    self.read_assets(document)
                return {
                    "document_id": document.document_id,
                    "revision": document.revision,
                    "spec_digest": spec_digest,
                    "asset_manifest_digest": asset_digest,
                    "renderer_version": RENDERER_VERSION,
                    "approved": approved,
                    "approval_id": record["approval_id"] if approved else None,
                }
        except sqlite3.Error:
            raise StorageError() from None

    def approval_history(self, document_id: str) -> dict:
        """Read persisted local acknowledgements, including superseded revisions.

        This is a database record history, not tamper-proof audit or reviewer
        authentication. No old record grants export rights to a new head.
        """
        try:
            with self._connect() as connection:
                # Keep the head, digests and approval rows on one SQLite
                # read snapshot even if a concurrent command advances the head.
                connection.execute("BEGIN")
                document, spec_digest, asset_digest = self._approval_snapshot(
                    connection, document_id
                )
                rows = connection.execute(
                    """
                    SELECT approval.revision, approval.approval_id, approval.spec_digest,
                           approval.asset_manifest_digest, approval.renderer_version,
                           approval.created_at, attribution.principal_id,
                           attribution.policy_digest, attribution.recorded_at AS attributed_at
                    FROM design_approvals AS approval
                    LEFT JOIN design_approval_attributions AS attribution
                      ON attribution.document_id = approval.document_id
                     AND attribution.approval_id = approval.approval_id
                    WHERE approval.document_id = ?
                    ORDER BY approval.revision ASC, approval.created_at ASC,
                             approval.approval_id ASC
                    """,
                    (document_id,),
                ).fetchall()
                entries = []
                for record in rows:
                    is_current = record["revision"] == document.revision
                    matches_current = is_current and self._approval_matches(
                        record, spec_digest, asset_digest
                    )
                    entries.append(
                        {
                            "revision": record["revision"],
                            "approval_id": record["approval_id"],
                            "spec_digest": record["spec_digest"],
                            "asset_manifest_digest": record["asset_manifest_digest"],
                            "renderer_version": record["renderer_version"],
                            "created_at": record["created_at"],
                            "principal_id": record["principal_id"],
                            "policy_digest": record["policy_digest"],
                            "attributed_at": record["attributed_at"],
                            "is_current_head": is_current,
                            "matches_current_snapshot": matches_current,
                        }
                    )
                return {
                    "document_id": document.document_id,
                    "current_revision": document.revision,
                    "current_renderer_version": RENDERER_VERSION,
                    "approvals": entries,
                }
        except sqlite3.Error:
            raise StorageError() from None

    def approve(
        self,
        document_id: str,
        request: ApprovalRequest,
        *,
        reviewer: ReviewerContext | None = None,
    ) -> dict:
        """Atomically bind local acknowledgement and optional reviewer attribution."""
        try:
            with self._write_transaction() as connection:
                document, spec_digest, asset_digest = self._approval_snapshot(
                    connection, document_id
                )
                if request.expected_revision != document.revision:
                    raise RevisionConflictError()

                existing_by_key = connection.execute(
                    """
                    SELECT revision, spec_digest, asset_manifest_digest, renderer_version
                    FROM design_approvals
                    WHERE document_id = ? AND approval_id = ?
                    """,
                    (document_id, request.approval_id),
                ).fetchone()
                if existing_by_key is not None and (
                    existing_by_key["revision"] != request.expected_revision
                    or not hmac.compare_digest(
                        existing_by_key["renderer_version"], RENDERER_VERSION
                    )
                    or not hmac.compare_digest(existing_by_key["spec_digest"], request.spec_digest)
                    or not hmac.compare_digest(
                        existing_by_key["asset_manifest_digest"], request.asset_manifest_digest
                    )
                ):
                    raise IdempotencyConflictError()

                attribution = connection.execute(
                    """
                    SELECT principal_id, policy_digest FROM design_approval_attributions
                    WHERE document_id = ? AND approval_id = ?
                    """,
                    (document_id, request.approval_id),
                ).fetchone()
                if existing_by_key is not None:
                    if reviewer is None and attribution is not None:
                        raise IdempotencyConflictError()
                    if reviewer is not None and (
                        attribution is None
                        or not hmac.compare_digest(
                            attribution["principal_id"], reviewer.principal_id
                        )
                        or not hmac.compare_digest(
                            attribution["policy_digest"], reviewer.policy_digest
                        )
                    ):
                        # Never retroactively attach an identity to an older
                        # anonymous approval, or let a different principal replay.
                        raise IdempotencyConflictError()

                if not (
                    hmac.compare_digest(request.spec_digest, spec_digest)
                    and hmac.compare_digest(request.asset_manifest_digest, asset_digest)
                ):
                    raise ApprovalDigestConflictError()

                existing = self._approval_record(connection, document_id, document.revision)
                if existing is not None and existing["approval_id"] != request.approval_id:
                    raise ApprovalConflictError()
                if existing is not None and not self._approval_matches(
                    existing, spec_digest, asset_digest
                ):
                    raise ApprovalDigestConflictError()

                # Verify complete asset bytes against their immutable refs before
                # recording approval, even if an idempotent replay already exists.
                self._assert_bound_assets(document)
                self._assert_assets_indexed(connection, document)
                self.read_assets(document)

                replayed = existing is not None
                if not replayed:
                    connection.execute(
                        """
                        INSERT INTO design_approvals
                            (document_id, revision, approval_id, spec_digest,
                             asset_manifest_digest, renderer_version, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            document_id,
                            document.revision,
                            request.approval_id,
                            spec_digest,
                            asset_digest,
                            RENDERER_VERSION,
                            _now(),
                        ),
                    )
                    if reviewer is not None:
                        connection.execute(
                            """
                            INSERT INTO design_approval_attributions
                                (document_id, approval_id, principal_id,
                                 policy_digest, recorded_at)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (
                                document_id,
                                request.approval_id,
                                reviewer.principal_id,
                                reviewer.policy_digest,
                                _now(),
                            ),
                        )
                return {
                    "document_id": document_id,
                    "revision": document.revision,
                    "approval_id": request.approval_id,
                    "spec_digest": spec_digest,
                    "asset_manifest_digest": asset_digest,
                    "renderer_version": RENDERER_VERSION,
                    "principal_id": reviewer.principal_id if reviewer is not None else None,
                    "policy_digest": reviewer.policy_digest if reviewer is not None else None,
                    "replayed": replayed,
                }
        except sqlite3.Error:
            raise StorageError() from None

    def _approved_snapshot(
        self,
        connection: sqlite3.Connection,
        document_id: str,
        revision: int,
        *,
        required_policy_digest: str | None,
    ) -> tuple[DesignDocument, str, str, str]:
        """Use a single serialized SQLite snapshot for all protected outputs."""
        document, spec_digest, asset_digest = self._approval_snapshot(connection, document_id)
        if revision != document.revision:
            raise RevisionConflictError()
        record = self._approval_record(connection, document_id, revision)
        if record is None or not self._approval_matches(record, spec_digest, asset_digest):
            raise ApprovalRequiredError()
        attribution = connection.execute(
            """
            SELECT policy_digest FROM design_approval_attributions
            WHERE document_id = ? AND approval_id = ?
            """,
            (document_id, record["approval_id"]),
        ).fetchone()
        if required_policy_digest is not None:
            if attribution is None or not hmac.compare_digest(
                attribution["policy_digest"], required_policy_digest
            ):
                raise ApprovalRequiredError()
        elif attribution is not None:
            # Do not downgrade an authenticated approval to anonymous export.
            raise ApprovalRequiredError()
        self._assert_bound_assets(document)
        self._assert_assets_indexed(connection, document)
        svg = render_svg(document, assets=self.read_assets(document))
        return document, spec_digest, asset_digest, svg

    def approved_svg(
        self, document_id: str, revision: int, *, required_policy_digest: str | None = None
    ) -> str:
        """Export the currently approved head, never stale or unverified history."""
        if type(revision) is not int or revision < 1:
            raise NotFoundError()
        try:
            with self._write_transaction() as connection:
                return self._approved_snapshot(
                    connection,
                    document_id,
                    revision,
                    required_policy_digest=required_policy_digest,
                )[3]
        except sqlite3.Error:
            raise StorageError() from None

    def ocr_target(
        self, document_id: str, revision: int, *, required_policy_digest: str | None = None
    ) -> dict:
        """Freeze an OCR input target without asserting that OCR ran or passed."""
        if type(revision) is not int or revision < 1:
            raise NotFoundError()
        try:
            with self._write_transaction() as connection:
                document, spec_digest, asset_digest, svg = self._approved_snapshot(
                    connection,
                    document_id,
                    revision,
                    required_policy_digest=required_policy_digest,
                )
                expected: dict[str, str] = {}
                missing_fields: list[str] = []
                for role in ("title", "price", "cta"):
                    matching = [
                        node
                        for node in document.nodes
                        if isinstance(node, TextNode) and node.role == role and node.visible
                    ]
                    if len(matching) != 1 or not matching[0].plain_text:
                        # A missing or hidden field must never be fabricated
                        # from an unrelated Brief or default PosterSpec.
                        missing_fields.append(role)
                    else:
                        expected[role] = matching[0].plain_text
                record = self._approval_record(connection, document_id, revision)
                if record is None:
                    raise ApprovalRequiredError()
                return {
                    "document_id": document_id,
                    "revision": revision,
                    "approval_id": record["approval_id"],
                    "spec_digest": spec_digest,
                    "asset_manifest_digest": asset_digest,
                    "renderer_version": RENDERER_VERSION,
                    "svg_sha256": hashlib.sha256(svg.encode("utf-8")).hexdigest(),
                    "expected_fields": expected,
                    "missing_fields": missing_fields,
                    "ocr_status": "NOT_RUN",
                    "runtime_attested": False,
                    "quality_verified": False,
                    "release_ready": False,
                }
        except sqlite3.Error:
            raise StorageError() from None

    # ----------------------------------------------------------------- execute

    def execute(self, document_id: str, command: CommandBatch) -> CommandResult:
        """Apply one command batch atomically, with revision and idempotency checks."""

        if not _valid_document_id(document_id):
            raise NotFoundError()
        batch = command
        fingerprint = _fingerprint(batch)
        request_json = _canonical_json(batch.model_dump(mode="json"))
        source_texts_json = _canonical_json(_source_texts(batch))

        try:
            with self._write_transaction() as connection:
                design = connection.execute(
                    "SELECT document_id FROM designs WHERE document_id = ?",
                    (document_id,),
                ).fetchone()
                if design is None:
                    raise NotFoundError()

                existing = connection.execute(
                    """
                    SELECT fingerprint, result_revision
                    FROM commands
                    WHERE document_id = ? AND command_id = ?
                    """,
                    (document_id, batch.command_id),
                ).fetchone()
                if existing is not None:
                    if not hmac.compare_digest(existing["fingerprint"], fingerprint):
                        raise IdempotencyConflictError()
                    replayed = self._load_revision(
                        connection,
                        document_id,
                        existing["result_revision"],
                    )
                    return CommandResult(
                        document=replayed,
                        command_id=batch.command_id,
                        replayed=True,
                    )

                # Only the trusted candidate application path can allocate new
                # IDs in this namespace. Preserve exact legacy command replays.
                if re.fullmatch(r"apply_mask_[0-9a-f]{32}", batch.command_id):
                    raise InvalidCommandError("reserved background application command ID")

                head = connection.execute(
                    """
                    SELECT revision, undo_stack, redo_stack
                    FROM heads
                    WHERE document_id = ?
                    """,
                    (document_id,),
                ).fetchone()
                if head is None:
                    raise NotFoundError()
                if batch.expected_revision != head["revision"]:
                    raise RevisionConflictError()

                head_revision = head["revision"]
                undo_stack = list(json.loads(head["undo_stack"]))
                redo_stack = list(json.loads(head["redo_stack"]))
                new_revision = head_revision + 1

                if len(batch.operations) == 1 and isinstance(batch.operations[0], Undo):
                    if not undo_stack:
                        raise NothingToUndoError()
                    target_revision = undo_stack.pop()
                    redo_stack.append(head_revision)
                    candidate = self._load_revision(connection, document_id, target_revision)
                    candidate = candidate.model_copy(update={"revision": new_revision})
                elif len(batch.operations) == 1 and isinstance(batch.operations[0], Redo):
                    if not redo_stack:
                        raise NothingToRedoError()
                    target_revision = redo_stack.pop()
                    undo_stack.append(head_revision)
                    candidate = self._load_revision(connection, document_id, target_revision)
                    candidate = candidate.model_copy(update={"revision": new_revision})
                elif len(batch.operations) == 1 and isinstance(
                    batch.operations[0], RestoreRevision
                ):
                    target_revision = batch.operations[0].revision
                    if target_revision >= head_revision:
                        raise InvalidCommandError("restore source must be an earlier revision")
                    candidate = self._load_revision(connection, document_id, target_revision)
                    self.read_assets(candidate)
                    candidate = candidate.model_copy(update={"revision": new_revision})
                    undo_stack.append(head_revision)
                    redo_stack = []
                else:
                    if any(
                        isinstance(op, (Undo, Redo, RestoreRevision)) for op in batch.operations
                    ):
                        raise InvalidCommandError()
                    candidate = self._load_revision(connection, document_id, head_revision)
                    candidate = self._project_edits(candidate, batch.operations)
                    candidate = candidate.model_copy(update={"revision": new_revision})
                    undo_stack.append(head_revision)
                    redo_stack = []

                try:
                    candidate = DesignDocument.model_validate(candidate.model_dump(mode="json"))
                except ValidationError:
                    raise InvalidCommandError() from None

                self._assert_bound_assets(candidate)
                self._assert_assets_indexed(connection, candidate)

                return self._commit_revision(
                    connection,
                    candidate,
                    head_revision,
                    undo_stack,
                    redo_stack,
                    command_id=batch.command_id,
                    fingerprint=fingerprint,
                    actor=batch.actor,
                    request_json=request_json,
                    source_texts_json=source_texts_json,
                )
        except sqlite3.Error:
            raise StorageError() from None

    def _commit_revision(
        self,
        connection: sqlite3.Connection,
        candidate: DesignDocument,
        parent_revision: int,
        undo_stack: list[int],
        redo_stack: list[int],
        *,
        command_id: str,
        fingerprint: str,
        actor: str,
        request_json: str,
        source_texts_json: str,
    ) -> CommandResult:
        """Write the snapshot, head and command receipt in the caller's transaction."""
        document_id = candidate.document_id
        revision = candidate.revision
        source = self._load_revision(connection, document_id, parent_revision)
        self._assert_brand_transition(source, candidate)
        connection.execute(
            """
            INSERT INTO revisions
                (document_id, revision, parent_revision, document_json, command_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                document_id,
                revision,
                parent_revision,
                candidate.model_dump_json(),
                command_id,
                _now(),
            ),
        )
        connection.execute(
            """
            UPDATE heads SET revision = ?, undo_stack = ?, redo_stack = ?
            WHERE document_id = ?
            """,
            (
                revision,
                _canonical_json(undo_stack),
                _canonical_json(redo_stack),
                document_id,
            ),
        )
        connection.execute(
            """
            INSERT INTO commands
                (document_id, command_id, fingerprint, result_revision, actor,
                 request_json, source_texts_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                document_id,
                command_id,
                fingerprint,
                revision,
                actor,
                request_json,
                source_texts_json,
                _now(),
            ),
        )
        return CommandResult(document=candidate, command_id=command_id, replayed=False)

    @staticmethod
    def _background_application_request(
        expected_revision: int,
        operation_id: str,
        candidate_sha256: str,
        approval_id: str,
        reviewer: ReviewerContext,
    ) -> str:
        return _canonical_json(
            {
                "command_id": "apply_" + operation_id,
                "expected_revision": expected_revision,
                "actor": "user",
                "operations": [
                    {
                        "op": "apply_background_candidate",
                        "operation_id": operation_id,
                        "candidate_sha256": candidate_sha256,
                        "approval_id": approval_id,
                        "principal_id": reviewer.principal_id,
                        "policy_digest": reviewer.policy_digest,
                    }
                ],
            }
        )

    def read_background_application(
        self,
        document_id: str,
        expected_revision: int,
        operation_id: str,
        candidate_sha256: str,
        *,
        reviewer: ReviewerContext,
    ) -> dict:
        """Read an existing committed application without running or applying anything."""
        if (
            not _valid_document_id(document_id)
            or type(expected_revision) is not int
            or expected_revision < 1
            or not re.fullmatch(r"mask_[0-9a-f]{32}", operation_id)
            or not re.fullmatch(r"[0-9a-f]{64}", candidate_sha256)
        ):
            raise InvalidCommandError()
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                result, _, _ = self._read_background_application(
                    connection,
                    document_id,
                    expected_revision,
                    operation_id,
                    candidate_sha256,
                    reviewer=reviewer,
                )
                return result
        except sqlite3.Error:
            raise StorageError() from None

    def _read_background_application(
        self,
        connection: sqlite3.Connection,
        document_id: str,
        expected_revision: int,
        operation_id: str,
        candidate_sha256: str,
        *,
        reviewer: ReviewerContext,
    ) -> tuple[dict, sqlite3.Row, DesignDocument]:
        """Validate a committed receipt within the caller's read snapshot."""
        from .background_candidates import _authorize, _result, _row

        command_id = "apply_" + operation_id
        row = _row(connection, operation_id)
        _authorize(
            row,
            document_id,
            expected_revision,
            reviewer.principal_id,
            reviewer.policy_digest,
        )
        receipt = _result(row)
        if receipt["status"] != "EXECUTED":
            raise NotFoundError()
        if receipt["candidate_sha256"] != candidate_sha256:
            raise IdempotencyConflictError()
        command = connection.execute(
            """
            SELECT fingerprint, result_revision, actor, request_json
            FROM commands WHERE document_id = ? AND command_id = ?
            """,
            (document_id, command_id),
        ).fetchone()
        if command is None:
            raise NotFoundError()
        request_json = self._background_application_request(
            expected_revision,
            operation_id,
            candidate_sha256,
            receipt["approval_id"],
            reviewer,
        )
        fingerprint = hashlib.sha256(request_json.encode("utf-8")).hexdigest()
        if (
            command["actor"] != "user"
            or command["request_json"] != request_json
            or not hmac.compare_digest(command["fingerprint"], fingerprint)
            or command["result_revision"] != expected_revision + 1
        ):
            raise StorageError()
        result_revision = command["result_revision"]
        revision_row = connection.execute(
            """
            SELECT parent_revision, command_id FROM revisions
            WHERE document_id = ? AND revision = ?
            """,
            (document_id, result_revision),
        ).fetchone()
        head = connection.execute(
            "SELECT revision FROM heads WHERE document_id = ?", (document_id,)
        ).fetchone()
        if (
            revision_row is None
            or revision_row["parent_revision"] != expected_revision
            or revision_row["command_id"] != command_id
            or head is None
            or head["revision"] < result_revision
        ):
            raise StorageError()
        committed = self._load_revision(connection, document_id, result_revision)
        if committed.document_id != document_id or committed.revision != result_revision:
            raise StorageError()
        self._assert_assets_indexed(connection, committed)
        self.read_assets(committed)
        result = {
            "document_id": document_id,
            "source_revision": expected_revision,
            "operation_id": operation_id,
            "candidate_sha256": candidate_sha256,
            "command_id": command_id,
            "applied_revision": result_revision,
            "current_revision": head["revision"],
            "quality_verified": False,
            "release_ready": False,
        }
        return result, row, committed

    def verify_background_application_transition(
        self,
        document_id: str,
        expected_revision: int,
        operation_id: str,
        candidate_sha256: str,
        *,
        reviewer: ReviewerContext,
    ) -> dict:
        """Prove a historical background-only transition for advisory revalidation."""
        if (
            not _valid_document_id(document_id)
            or type(expected_revision) is not int
            or expected_revision < 1
            or not re.fullmatch(r"mask_[0-9a-f]{32}", operation_id)
            or not re.fullmatch(r"[0-9a-f]{64}", candidate_sha256)
        ):
            raise InvalidCommandError()
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                return self._verify_background_application_transition(
                    connection,
                    document_id,
                    expected_revision,
                    operation_id,
                    candidate_sha256,
                    reviewer=reviewer,
                )
        except sqlite3.Error:
            raise StorageError() from None

    def _verify_background_application_transition(
        self,
        connection: sqlite3.Connection,
        document_id: str,
        expected_revision: int,
        operation_id: str,
        candidate_sha256: str,
        *,
        reviewer: ReviewerContext,
    ) -> dict:
        from app.mask_composite import MaskError

        from .background_candidates import _result
        from .background_preview import verify_committed_background_preview

        result, row, committed = self._read_background_application(
            connection,
            document_id,
            expected_revision,
            operation_id,
            candidate_sha256,
            reviewer=reviewer,
        )
        source = self._load_revision(connection, document_id, expected_revision)
        if source.document_id != document_id or source.revision != expected_revision:
            raise StorageError()

        approvals = []
        for document in (source, committed):
            record = self._approval_record(connection, document_id, document.revision)
            spec, manifest = snapshot_digests(document)
            if record is None or not self._approval_matches(record, spec, manifest):
                raise ApprovalRequiredError()
            attribution = connection.execute(
                """
                SELECT policy_digest FROM design_approval_attributions
                WHERE document_id = ? AND approval_id = ?
                """,
                (document_id, record["approval_id"]),
            ).fetchone()
            if attribution is None or not hmac.compare_digest(
                attribution["policy_digest"], reviewer.policy_digest
            ):
                raise ApprovalRequiredError()
            self._assert_bound_assets(document)
            self._assert_assets_indexed(connection, document)
            approvals.append(record["approval_id"])
        if approvals[0] != row["approval_id"] or approvals[0] == approvals[1]:
            raise ApprovalRequiredError()

        try:
            preview = verify_committed_background_preview(
                source,
                self.read_assets(source),
                committed,
                self.read_assets(committed),
                _result(row),
                row["candidate_png"],
            )
        except (MaskError, ValidationError):
            raise StorageError() from None

        return {
            **result,
            "source_approval_id": approvals[0],
            "result_approval_id": approvals[1],
            "source_png_sha256": row["png_sha256"],
            "result_png_sha256": preview.raster.png_sha256,
            "source_svg_sha256": row["svg_sha256"],
            "result_svg_sha256": preview.raster.svg_sha256,
            "rasterizer": preview.raster.rasterizer,
        }

    def apply_background_candidate(
        self,
        document_id: str,
        expected_revision: int,
        operation_id: str,
        candidate_sha256: str,
        *,
        reviewer: ReviewerContext,
    ) -> CommandResult:
        """Commit a verified candidate once after a trusted explicit apply decision.

        Internal entry point only. The caller must enforce apply authorization;
        export permission alone is not authority to mutate a document.
        """
        from app.mask_composite import MaskError

        from .background_candidates import _authorize, _result, _row
        from .background_preview import prepare_background_preview

        if (
            not _valid_document_id(document_id)
            or type(expected_revision) is not int
            or expected_revision < 1
            or not re.fullmatch(r"mask_[0-9a-f]{32}", operation_id)
            or not re.fullmatch(r"[0-9a-f]{64}", candidate_sha256)
        ):
            raise InvalidCommandError()
        command_id = "apply_" + operation_id
        try:
            with self._write_transaction() as connection:
                row = _row(connection, operation_id)
                _authorize(
                    row,
                    document_id,
                    expected_revision,
                    reviewer.principal_id,
                    reviewer.policy_digest,
                )
                receipt = _result(row)
                if receipt["status"] != "EXECUTED":
                    raise InvalidCommandError("background candidate is not available")
                if receipt["candidate_sha256"] != candidate_sha256:
                    raise IdempotencyConflictError()
                request_json = self._background_application_request(
                    expected_revision,
                    operation_id,
                    candidate_sha256,
                    receipt["approval_id"],
                    reviewer,
                )
                fingerprint = hashlib.sha256(request_json.encode("utf-8")).hexdigest()
                existing = connection.execute(
                    """
                    SELECT fingerprint, result_revision FROM commands
                    WHERE document_id = ? AND command_id = ?
                    """,
                    (document_id, command_id),
                ).fetchone()
                if existing is not None:
                    if not hmac.compare_digest(existing["fingerprint"], fingerprint):
                        raise IdempotencyConflictError()
                    _, _, committed = self._read_background_application(
                        connection,
                        document_id,
                        expected_revision,
                        operation_id,
                        candidate_sha256,
                        reviewer=reviewer,
                    )
                    return CommandResult(document=committed, command_id=command_id, replayed=True)

                source, _, _, _ = self._approved_snapshot(
                    connection,
                    document_id,
                    expected_revision,
                    required_policy_digest=reviewer.policy_digest,
                )
                if source.brand_policy is not None:
                    raise InvalidCommandError("BRAND_BACKGROUND_IMAGE")
                approval = self._approval_record(connection, document_id, expected_revision)
                if approval is None or approval["approval_id"] != receipt["approval_id"]:
                    raise ApprovalRequiredError()
                assets = self.read_assets(source)
                preview = prepare_background_preview(source, assets, receipt, row["candidate_png"])
                if (
                    preview.document.document_id != document_id
                    or preview.document.revision != expected_revision
                    or preview.asset_ref not in preview.document.asset_refs
                ):
                    raise InvalidCommandError()
                ref = preview.asset_ref
                raw = preview.asset_png
                if (
                    ref.media_type != "image/png"
                    or ref.byte_size != len(raw)
                    or not 0 < len(raw) <= MAX_ASSET_BYTES
                    or ref.sha256 != hashlib.sha256(raw).hexdigest()
                ):
                    raise AssetInvalidError()
                # Publication is content-addressed; rollback may leave an
                # unreferenced file, but never a visible partial revision.
                self._publish_asset(sha256=ref.sha256, raw=raw)
                connection.execute(
                    """
                    INSERT INTO assets (document_id, asset_id, sha256, media_type, byte_size)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(document_id, asset_id) DO NOTHING
                    """,
                    (document_id, ref.asset_id, ref.sha256, ref.media_type, ref.byte_size),
                )
                payload = preview.document.model_dump(mode="json")
                payload["revision"] = expected_revision + 1
                candidate = DesignDocument.model_validate(payload)
                self._assert_bound_assets(candidate)
                self._assert_assets_indexed(connection, candidate)
                head = connection.execute(
                    "SELECT undo_stack FROM heads WHERE document_id = ?", (document_id,)
                ).fetchone()
                if head is None:
                    raise NotFoundError()
                undo_stack = list(json.loads(head["undo_stack"]))
                undo_stack.append(expected_revision)
                return self._commit_revision(
                    connection,
                    candidate,
                    expected_revision,
                    undo_stack,
                    [],
                    command_id=command_id,
                    fingerprint=fingerprint,
                    actor="user",
                    request_json=request_json,
                    source_texts_json="[]",
                )
        except (MaskError, ValidationError):
            raise InvalidCommandError("background candidate verification failed") from None
        except sqlite3.Error:
            raise StorageError() from None

    # --------------------------------------------------------- edit proposals

    @staticmethod
    def _snapshot_digest(document: DesignDocument) -> str:
        return hashlib.sha256(
            _canonical_json(document.model_dump(mode="json")).encode()
        ).hexdigest()

    @staticmethod
    def _assert_brand_transition(before: DesignDocument, after: DesignDocument) -> None:
        if before.brand_policy != after.brand_policy:
            raise InvalidCommandError("BRAND_BINDING_MISMATCH")
        if before.brand_policy is None:
            return
        try:
            validate_brand_transition(
                before, after, kit=before.brand_policy.kit, pin=before.brand_policy.pin
            )
        except (BrandPolicyError, ValidationError) as exc:
            code = exc.code if isinstance(exc, BrandPolicyError) else "BRAND_POLICY_INVALID"
            raise InvalidCommandError(code) from None

    def _project_edits(self, document: DesignDocument, operations) -> DesignDocument:
        source = document
        try:
            for operation in operations:
                document = self._apply_operation(document, operation)
                if source.brand_policy is not None:
                    # Reject even a transient illegal operation that a later
                    # operation would reverse; the command receipt is immutable.
                    self._assert_brand_transition(
                        source, document.model_copy(update={"revision": source.revision + 1})
                    )
            candidate = DesignDocument.model_validate(document.model_dump(mode="json"))
        except ValidationError:
            raise InvalidCommandError() from None
        # Proposal projections keep their source revision until explicit apply.
        # Check the next-revision form without changing that existing contract.
        self._assert_brand_transition(
            source, candidate.model_copy(update={"revision": source.revision + 1})
        )
        return candidate

    def propose_edit(self, document_id: str, request: EditProposalRequest) -> dict:
        """Store a frozen suggestion without committing a document revision."""
        if not _valid_document_id(document_id):
            raise NotFoundError()
        from .models import RENDERER_VERSION

        raw = _canonical_json(request.model_dump(mode="json"))
        fingerprint = hashlib.sha256(raw.encode()).hexdigest()
        try:
            with self._write_transaction() as connection:
                existing = connection.execute(
                    "SELECT * FROM design_edit_proposals WHERE document_id=? AND request_id=?",
                    (document_id, request.request_id),
                ).fetchone()
                if existing is not None:
                    if existing["fingerprint"] != fingerprint:
                        raise IdempotencyConflictError()
                    return self._proposal_view(connection, existing)
                head = connection.execute(
                    "SELECT revision FROM heads WHERE document_id=?", (document_id,)
                ).fetchone()
                if head is None:
                    raise NotFoundError()
                if head["revision"] != request.expected_revision:
                    raise RevisionConflictError()
                base = self._load_revision(connection, document_id, head["revision"])
                candidate = self._project_edits(base, request.operations)
                self.read_assets(candidate)
                proposal_id = "prop_" + uuid.uuid4().hex
                connection.execute(
                    """INSERT INTO design_edit_proposals
                       (proposal_id,document_id,request_id,request_json,fingerprint,
                        base_digest,candidate_digest,renderer_version,created_at)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        proposal_id,
                        document_id,
                        request.request_id,
                        raw,
                        fingerprint,
                        self._snapshot_digest(base),
                        self._snapshot_digest(candidate),
                        RENDERER_VERSION,
                        _now(),
                    ),
                )
                row = connection.execute(
                    "SELECT * FROM design_edit_proposals WHERE proposal_id=?", (proposal_id,)
                ).fetchone()
                return self._proposal_view(connection, row)
        except sqlite3.Error:
            raise StorageError() from None

    def _proposal_view(self, connection: sqlite3.Connection, row) -> dict:
        from .models import RENDERER_VERSION

        try:
            request = EditProposalRequest.model_validate_json(row["request_json"])
        except ValidationError:
            raise StorageError() from None
        fingerprint = hashlib.sha256(
            _canonical_json(request.model_dump(mode="json")).encode()
        ).hexdigest()
        base = self._load_revision(connection, row["document_id"], request.expected_revision)
        if (
            row["fingerprint"] != fingerprint
            or row["base_digest"] != self._snapshot_digest(base)
            or row["renderer_version"] != RENDERER_VERSION
        ):
            raise IdempotencyConflictError()
        candidate = self._project_edits(base, request.operations)
        if row["candidate_digest"] != self._snapshot_digest(candidate):
            raise IdempotencyConflictError()
        head = connection.execute(
            "SELECT revision FROM heads WHERE document_id=?", (row["document_id"],)
        ).fetchone()
        batch = application_command(row["proposal_id"], request)
        receipt = connection.execute(
            "SELECT fingerprint,result_revision FROM commands WHERE document_id=? AND command_id=?",
            (row["document_id"], batch.command_id),
        ).fetchone()
        if receipt is not None and receipt["fingerprint"] != _fingerprint(batch):
            raise IdempotencyConflictError()
        status = (
            "APPLIED"
            if receipt is not None
            else "PENDING"
            if head["revision"] == request.expected_revision
            else "STALE"
        )
        return {
            "proposal_id": row["proposal_id"],
            "document_id": row["document_id"],
            "request_id": request.request_id,
            "summary": request.summary,
            "base_revision": request.expected_revision,
            "current_revision": head["revision"],
            "status": status,
            "applied_revision": receipt["result_revision"] if receipt else None,
            "operations": request.model_dump(mode="json")["operations"],
            "candidate_document": candidate.model_dump(mode="json"),
            "base_document": base.model_dump(mode="json"),
            "created_at": row["created_at"],
        }

    def get_edit_proposal(self, document_id: str, proposal_id: str) -> dict:
        if not _valid_document_id(document_id) or not re.fullmatch(
            r"prop_[0-9a-f]{32}", proposal_id
        ):
            raise NotFoundError()
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                row = connection.execute(
                    "SELECT * FROM design_edit_proposals WHERE document_id=? AND proposal_id=?",
                    (document_id, proposal_id),
                ).fetchone()
                if row is None:
                    raise NotFoundError()
                return self._proposal_view(connection, row)
        except sqlite3.Error:
            raise StorageError() from None

    def list_edit_proposals(self, document_id: str, limit: int = 20) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= 50:
            raise InvalidCommandError()
        if not _valid_document_id(document_id):
            raise NotFoundError()
        try:
            with self._connect() as connection:
                connection.execute("BEGIN")
                if (
                    connection.execute(
                        "SELECT 1 FROM heads WHERE document_id=?", (document_id,)
                    ).fetchone()
                    is None
                ):
                    raise NotFoundError()
                rows = connection.execute(
                    "SELECT * FROM design_edit_proposals WHERE document_id=? ORDER BY created_at DESC,proposal_id DESC LIMIT ?",
                    (document_id, limit),
                ).fetchall()
                return [
                    {
                        key: value
                        for key, value in self._proposal_view(connection, row).items()
                        if key not in {"candidate_document", "base_document", "operations"}
                    }
                    for row in rows
                ]
        except sqlite3.Error:
            raise StorageError() from None

    def apply_edit_proposal(self, document_id: str, proposal_id: str) -> CommandResult:
        proposal = self.get_edit_proposal(document_id, proposal_id)
        if proposal["status"] == "STALE":
            raise RevisionConflictError()
        request = EditProposalRequest.model_validate(
            {
                "request_id": proposal["request_id"],
                "expected_revision": proposal["base_revision"],
                "summary": proposal["summary"],
                "operations": proposal["operations"],
            }
        )
        if proposal["status"] != "APPLIED":
            self.read_assets(DesignDocument.model_validate(proposal["candidate_document"]))
        return self.execute(document_id, application_command(proposal_id, request))

    # --------------------------------------------------------------- internals

    def _load_revision(
        self,
        connection: sqlite3.Connection,
        document_id: str,
        revision: int,
    ) -> DesignDocument:
        row = connection.execute(
            """
            SELECT document_json
            FROM revisions
            WHERE document_id = ? AND revision = ?
            """,
            (document_id, revision),
        ).fetchone()
        if row is None:
            raise StorageError()
        return self._decode_snapshot(connection, row["document_json"], document_id, revision)

    @staticmethod
    def _decode_snapshot(
        connection: sqlite3.Connection,
        raw: str,
        document_id: str,
        revision: int | None = None,
    ) -> DesignDocument:
        try:
            document = DesignDocument.model_validate_json(raw)
            if document.document_id != document_id or (
                revision is not None and document.revision != revision
            ):
                raise StorageError("design snapshot identity mismatch")
            anchor = connection.execute(
                "SELECT policy_json FROM design_brand_bindings WHERE document_id=?",
                (document_id,),
            ).fetchone()
            if (anchor is None) != (document.brand_policy is None):
                raise StorageError("design brand binding mismatch")
            if anchor is not None:
                if connection.execute("PRAGMA user_version").fetchone()[0] != _BRANDED_DB_VERSION:
                    raise StorageError("brand binding requires branded database version")
                policy = BrandPolicy.model_validate_json(anchor["policy_json"])
                if policy != document.brand_policy:
                    raise StorageError("design brand binding mismatch")
                validate_brand_document(document, kit=policy.kit, pin=policy.pin)
            return document
        except (ValidationError, BrandPolicyError):
            raise StorageError("invalid design snapshot") from None

    @staticmethod
    def _assert_bound_assets(document: DesignDocument) -> None:
        for ref in document.asset_refs:
            if ref.sha256 is None or ref.media_type is None or ref.byte_size is None:
                raise InvalidCommandError()

    @staticmethod
    def _assert_assets_indexed(
        connection: sqlite3.Connection,
        document: DesignDocument,
    ) -> None:
        for ref in document.asset_refs:
            row = connection.execute(
                """
                SELECT sha256, media_type, byte_size
                FROM assets
                WHERE document_id = ? AND asset_id = ?
                """,
                (document.document_id, ref.asset_id),
            ).fetchone()
            if row is None:
                raise AssetInvalidError()
            if not hmac.compare_digest(row["sha256"], ref.sha256 or ""):
                raise AssetInvalidError()
            if row["media_type"] != ref.media_type or row["byte_size"] != ref.byte_size:
                raise AssetInvalidError()

    @staticmethod
    def _find_node(document: DesignDocument, node_id: str):
        for node in document.nodes:
            if node.node_id == node_id:
                return node
        raise InvalidCommandError()

    @staticmethod
    def _replace_node(document: DesignDocument, node) -> DesignDocument:
        nodes = [node if item.node_id == node.node_id else item for item in document.nodes]
        return document.model_copy(update={"nodes": nodes})

    def _apply_operation(self, document: DesignDocument, operation) -> DesignDocument:
        if isinstance(operation, SetPrice):
            return self._apply_set_price(document, operation)

        node = self._find_node(document, operation.node_id)
        if node.locked and not isinstance(operation, SetNodeLock):
            raise LockedNodeError()

        if isinstance(operation, SetText):
            return self._apply_set_text(document, node, operation)
        if isinstance(operation, SetStyle):
            return self._apply_set_style(document, node, operation)
        if isinstance(operation, TransformNode):
            return self._apply_transform(document, node, operation)
        if isinstance(operation, SetNodeLock):
            return self._apply_set_lock(document, node, operation)
        if isinstance(operation, ReorderNode):
            return self._apply_reorder(document, node, operation)
        raise InvalidCommandError()

    @staticmethod
    def _apply_set_text(document: DesignDocument, node, operation: SetText) -> DesignDocument:
        if not isinstance(node, TextNode) or node.role not in {"title", "subtitle", "cta"}:
            raise InvalidCommandError()
        lines = DesignRepository._wrap_text(operation.text, node)
        return DesignRepository._replace_node(document, node.model_copy(update={"lines": lines}))

    @staticmethod
    def _wrap_text(text: str, node: TextNode) -> list[TextLine]:
        first_line = node.lines[0]
        if len(node.lines) > 1:
            spacing = node.lines[1].y - node.lines[0].y
            line_height = spacing if spacing > 0 else max(1.0, node.font_size * 1.2)
        else:
            line_height = max(1.0, node.font_size * 1.2)

        base_width = max(1, int(node.width // max(node.font_size, 1.0)))
        characters_per_line = max(base_width, math.ceil(len(text) / 12))
        chunks = split_text_chunks(text, characters_per_line)
        return [
            TextLine(
                text=chunk,
                x=first_line.x,
                y=first_line.y + index * line_height,
            )
            for index, chunk in enumerate(chunks)
        ]

    @staticmethod
    def _apply_set_price(document: DesignDocument, operation: SetPrice) -> DesignDocument:
        price_nodes = [node for node in document.nodes if node.role == "price"]
        if len(price_nodes) != 1 or not isinstance(price_nodes[0], TextNode):
            raise InvalidCommandError()
        price_node = price_nodes[0]
        if price_node.locked:
            raise LockedNodeError()

        facts = BusinessFacts(price=operation.price)
        first_line = price_node.lines[0]
        line = TextLine(
            text=format_price_text(facts.price, facts.currency),
            x=first_line.x,
            y=first_line.y,
        )
        updated_node = price_node.model_copy(update={"lines": [line]})
        return DesignRepository._replace_node(
            document.model_copy(update={"facts": facts}),
            updated_node,
        )

    @staticmethod
    def _apply_set_style(document: DesignDocument, node, operation: SetStyle) -> DesignDocument:
        changes: dict[str, object] = {}
        if operation.opacity is not None:
            changes["opacity"] = operation.opacity

        if isinstance(node, TextNode):
            if operation.color is not None:
                changes["color"] = operation.color
            if operation.font_size is not None:
                changes["font_size"] = operation.font_size
        elif isinstance(node, RectNode):
            if operation.font_size is not None:
                raise InvalidCommandError()
            if operation.color is not None:
                changes["fill"] = operation.color
        elif isinstance(node, ImageNode):
            if operation.color is not None or operation.font_size is not None:
                raise InvalidCommandError()
        else:
            raise InvalidCommandError()

        return DesignRepository._replace_node(document, node.model_copy(update=changes))

    @staticmethod
    def _apply_transform(
        document: DesignDocument,
        node,
        operation: TransformNode,
    ) -> DesignDocument:
        changes: dict[str, object] = {}
        if operation.x is not None:
            changes["x"] = operation.x
        if operation.y is not None:
            changes["y"] = operation.y
        if operation.width is not None:
            changes["width"] = operation.width
        if operation.height is not None:
            changes["height"] = operation.height
        if operation.rotation is not None:
            changes["rotation"] = operation.rotation

        if isinstance(node, TextNode):
            delta_x = operation.x - node.x if operation.x is not None else 0.0
            delta_y = operation.y - node.y if operation.y is not None else 0.0
            if delta_x or delta_y:
                changes["lines"] = [
                    line.model_copy(update={"x": line.x + delta_x, "y": line.y + delta_y})
                    for line in node.lines
                ]

        return DesignRepository._replace_node(document, node.model_copy(update=changes))

    @staticmethod
    def _apply_set_lock(document: DesignDocument, node, operation: SetNodeLock) -> DesignDocument:
        return DesignRepository._replace_node(
            document,
            node.model_copy(update={"locked": operation.locked}),
        )

    @staticmethod
    def _apply_reorder(document: DesignDocument, node, operation: ReorderNode) -> DesignDocument:
        nodes = list(document.nodes)
        if operation.index >= len(nodes):
            raise InvalidCommandError()
        current_index = nodes.index(node)
        nodes.pop(current_index)
        nodes.insert(operation.index, node)
        return document.model_copy(update={"nodes": nodes})
