"""Canonical render-target fingerprint, not proof of rendering or approval.

Callers must obtain the document identity, revision, template pin and snapshot
digests from a trusted repository. This value does not establish provenance,
resolve a template, render pixels, or authorize export.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from .template_identity import TemplateBinding


@dataclass(frozen=True)
class RevisionRenderTarget:
    document_id: str
    revision: int
    template: TemplateBinding
    spec_digest: str
    asset_manifest_digest: str

    def __post_init__(self) -> None:
        if (
            type(self.document_id) is not str
            or re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", self.document_id) is None
            or self.document_id.startswith("doc_v2_")
        ):
            raise ValueError("invalid persistent document id")
        if type(self.revision) is not int or not 1 <= self.revision <= 2**63 - 1:
            raise ValueError("invalid revision")
        if type(self.template) is not TemplateBinding:
            raise ValueError("validated template binding required")
        for value in (self.spec_digest, self.asset_manifest_digest):
            if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
                raise ValueError("invalid snapshot digest")

    @property
    def digest(self) -> str:
        payload = {
            "domain": "poster-agent/revision-render-target/v1",
            "document_id": self.document_id,
            "revision": self.revision,
            "template": {
                "id": self.template.template_id,
                "version": self.template.version,
                "sha256": self.template.digest,
            },
            "spec_digest": self.spec_digest,
            "asset_manifest_digest": self.asset_manifest_digest,
        }
        raw = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()
