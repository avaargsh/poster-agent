"""Candidate source metadata and initial geometry checks for versioned templates.

Not yet admitted by the legacy repository. A trusted caller must
supply the catalog and pin; a matching geometry is not provenance, pixel
validation, brand policy, or permission to approve/export.
"""

from __future__ import annotations

from .models import DesignDocument, PinnedTemplateSource, VersionedDesignDocument
from .template_catalog import Catalog, CatalogError, TemplateRecord

__all__ = ["PinnedTemplateSource", "verify_initial_geometry"]


def verify_initial_geometry(
    document: DesignDocument | VersionedDesignDocument,
    source: PinnedTemplateSource,
    catalog: Catalog,
) -> TemplateRecord:
    """Require exact canvas/slot geometry for a proposed initial revision.

    Later editing, measured text, product pixels and the storage transaction
    have separate contracts. No existing document is migrated or modified here.
    """
    if type(source) is not PinnedTemplateSource or type(catalog) is not Catalog:
        raise CatalogError("validated source and catalog required")
    # Revalidate mutable nested document state, including business facts.
    if type(document) not in (DesignDocument, VersionedDesignDocument):
        raise CatalogError("validated document required")
    snapshot = type(document).model_validate(document.model_dump(mode="python"))
    if isinstance(snapshot, VersionedDesignDocument) and snapshot.source != source:
        raise CatalogError("versioned template source mismatch")
    record = catalog.resolve(source.binding)
    if snapshot.revision != 1 or snapshot.source.template_id != record.binding.template_id:
        raise CatalogError("initial revision or template identity mismatch")
    if (snapshot.page.width, snapshot.page.height) != (record.width, record.height):
        raise CatalogError("canvas geometry mismatch")
    slots = {slot.role: slot for slot in record.slots}
    present = set()
    for node in snapshot.nodes:
        slot = slots.get(node.role)
        if slot is None or node.role in present:
            raise CatalogError("unexpected or duplicate template role")
        present.add(node.role)
        expected_kind = "image" if slot.kind == "image" else "text"
        if (
            node.node_type != expected_kind
            or (node.x, node.y, node.width, node.height)
            != (slot.x, slot.y, slot.width, slot.height)
            or not node.visible
            or node.rotation != 0
            or node.opacity != 1
        ):
            raise CatalogError("slot geometry or visibility mismatch")
    if any(slot.required and slot.role not in present for slot in record.slots):
        raise CatalogError("required template role missing")
    return record
