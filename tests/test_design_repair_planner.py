"""Conservative repair plans are suggestions, never mutation or acceptance."""

from app.designs.models import DesignDocument
from app.designs.repair_planner import plan_visual_repairs
from app.designs.visual_critic import VisualCriticObservationRequest


def _document():
    return DesignDocument.model_validate(
        {
            "document_id": "demo",
            "page": {"width": 1024, "height": 1024, "background": "#FFFFFF"},
            "nodes": [
                {
                    "node_id": "title",
                    "node_type": "text",
                    "role": "title",
                    "x": 100,
                    "y": 100,
                    "width": 300,
                    "height": 100,
                    "lines": [{"text": "Title", "x": 0, "y": 60}],
                    "font_size": 40,
                },
                {
                    "node_id": "price",
                    "node_type": "text",
                    "role": "price",
                    "x": 100,
                    "y": 400,
                    "width": 300,
                    "height": 100,
                    "lines": [{"text": "¥19.90", "x": 0, "y": 60}],
                },
            ],
            "font_refs": [{"family": "Noto Sans CJK SC", "weight": 700}],
            "facts": {"price": "19.90"},
            "source": {"template_id": "square-promo-v1"},
        }
    )


def _observations(y=0.11, **changes):
    finding = {
        "finding_id": "small-text",
        "category": "text_legibility",
        "severity": "major",
        "confidence": 0.9,
        "explanation": "Text is small",
        "suggested_action": "REVIEW_STYLE",
        "region": {"x": 0.11, "y": y, "width": 0.1, "height": 0.05},
    }
    finding.update(changes)
    return VisualCriticObservationRequest(
        svg_sha256="a" * 64, png_sha256="b" * 64, findings=[finding]
    )


def test_plan_drafts_existing_proposal_for_unambiguous_title_without_mutation():
    document = _document()
    before = document.model_dump(mode="json")
    result = plan_visual_repairs(document, _observations(), "c" * 64)
    proposal = result["proposal"]
    assert proposal["expected_revision"] == 1
    assert len(proposal["operations"]) == 1
    operation = proposal["operations"][0]
    assert operation["op"] == "set_style"
    assert operation["node_id"] == "title"
    assert operation["font_size"] == 44
    assert result["repair_authorized"] is False
    assert result["quality_verified"] is False
    assert result["release_ready"] is False
    assert document.model_dump(mode="json") == before
    assert plan_visual_repairs(document, _observations(), "c" * 64) == result


def test_plan_never_changes_price_or_locked_title():
    document = _document()
    assert plan_visual_repairs(document, _observations(y=0.41), "c" * 64)["proposal"] is None
    document.nodes[0].locked = True
    assert plan_visual_repairs(document, _observations(), "c" * 64)["proposal"] is None


def test_plan_abstains_on_missing_region_or_wrong_action():
    document = _document()
    for observations in (
        _observations(region=None),
        _observations(suggested_action="REVIEW_LAYOUT"),
        _observations(category="contrast"),
    ):
        result = plan_visual_repairs(document, observations, "c" * 64)
        assert result["proposal"] is None
        assert result["findings"][0]["disposition"] == "MANUAL_REVIEW"
