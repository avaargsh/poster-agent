"""Bounded native V3 copy edits and exact historical restoration.

Only trusted Python callers may use this seam. A measured PNG is a candidate,
not approval, a public write capability, or proof of SVG equivalence.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .brand_kit import validate_brand_transition
from .commands import CommandBatch, RestoreRevision, SetText
from .errors import InvalidCommandError, LockedNodeError
from .models import TextNode, VersionedDesignDocument
from .native_preview_receipt import NativePreviewArtifact
from .pinned_template_source import verify_initial_geometry
from .template_catalog import Catalog

# Bound local append-only history storage and command lookup; no silent pruning.
MAX_VERSIONED_REVISIONS = 100


@dataclass(frozen=True)
class VersionedRevision:
    document: VersionedDesignDocument
    preview: NativePreviewArtifact
    binding_sha256: str
    command_id: str | None = None
    restored_from: int | None = None


@dataclass(frozen=True)
class VersionedEditResult:
    revision: VersionedRevision
    replayed: bool


def checked_versioned_batch(batch: CommandBatch) -> CommandBatch:
    """Reuse the legacy typed command parser but admit only explicit user copy edits."""
    if type(batch) is not CommandBatch:
        raise InvalidCommandError("VERSIONED_COMMAND_INVALID")
    try:
        checked = CommandBatch.model_validate(batch.model_dump(mode="python"))
    except ValueError:
        raise InvalidCommandError("VERSIONED_COMMAND_INVALID") from None
    if (
        checked.actor != "user"
        or len(checked.operations) != 1
        or type(checked.operations[0]) not in (SetText, RestoreRevision)
    ):
        raise InvalidCommandError("VERSIONED_COMMAND_UNSUPPORTED")
    return checked


def title_node(document: VersionedDesignDocument) -> TextNode:
    titles = [node for node in document.nodes if node.role == "title"]
    if len(titles) != 1 or not isinstance(titles[0], TextNode) or titles[0].locked:
        raise InvalidCommandError("VERSIONED_TITLE_REQUIRED")
    return titles[0]


def requested_title(document: VersionedDesignDocument, operation: SetText) -> str:
    node = next((node for node in document.nodes if node.node_id == operation.node_id), None)
    if node is None:
        raise InvalidCommandError("VERSIONED_NODE_NOT_FOUND")
    if node.locked:
        raise LockedNodeError()
    if node != title_node(document):
        raise InvalidCommandError("VERSIONED_TITLE_REQUIRED")
    return operation.text.strip()


def validate_title_revision(
    root: VersionedDesignDocument, document: VersionedDesignDocument, catalog: Catalog
) -> None:
    """Only title lines and measured font size may differ from the proven root."""
    policy = root.brand_policy
    if policy is None or document.revision < 2:
        raise ValueError("versioned edit requires a branded root and new revision")
    original = title_node(root)
    edited = title_node(document)
    normalized_title = edited.model_copy(
        update={"lines": original.lines, "font_size": original.font_size}
    )
    normalized = document.model_copy(
        update={
            "revision": 1,
            "nodes": [
                normalized_title if node.node_id == edited.node_id else node
                for node in document.nodes
            ],
        }
    )
    if normalized != root:
        raise ValueError("versioned edit modified immutable template or protected nodes")
    # Reuse catalog and Brand Kit guards for the full projected snapshot.
    verify_initial_geometry(document.model_copy(update={"revision": 1}), root.source, catalog)
    validate_brand_transition(
        root.model_copy(update={"revision": document.revision - 1}),
        document,
        kit=policy.kit,
        pin=policy.pin,
    )


def edit_binding(
    document: VersionedDesignDocument,
    preview: NativePreviewArtifact,
    parent_sha256: str,
    batch: CommandBatch,
) -> str:
    payload = {
        "domain": "poster-agent/native-versioned-edit/v1",
        "parent_sha256": parent_sha256,
        "request": batch.model_dump(mode="json"),
        "preview_binding_sha256": preview.binding_digest(document),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
