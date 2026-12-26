"""The public design package exposes each supported symbol exactly once."""

import app.designs as designs


def test_public_exports_are_unique_and_include_versioned_contract():
    assert len(designs.__all__) == len(set(designs.__all__))
    assert designs.VERSIONED_SCHEMA_VERSION == 3
    assert designs.PinnedTemplateSource is not None
    assert designs.VersionedDesignDocument is not None
