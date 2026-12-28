"""V3 diagnostic route stays read-only and bound to the current native preview."""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

from test_design_branded_composite import brand_face as brand_face
from test_design_branded_composite import kit as kit
from test_design_branded_composite import profile as profile
from test_design_confirmed_candidate_http import configured as configured
from test_design_confirmed_candidate_http import confirmed_request as confirmed_request
from test_design_template_preview_api import local_client as local_client

from app.designs import candidate_ocr_diagnostic as diagnostic
from app.designs.commands import CommandBatch, SetText
from app.main import app


def test_current_native_ocr_diagnostic_guards_and_no_approval(confirmed_request, monkeypatch):
    client, db, _, url, request = confirmed_request
    confirmed = client.post(url, json=request)
    assert confirmed.status_code == 201
    document = confirmed.json()["document"]
    base = "/api/design-candidates/" + document["document_id"]
    raster = client.get(base + "/revisions/1/preview.png")
    query = {
        "binding_sha256": raster.headers["x-preview-binding-sha256"],
        "png_sha256": raster.headers["x-preview-png-sha256"],
    }
    endpoint = base + "/revisions/1/ocr-diagnostic"
    secret = "x" * 40
    monkeypatch.setattr(app.state, "design_ocr_runs_enabled", True)
    monkeypatch.setattr(
        app.state,
        "design_reviewer_policy_raw",
        json.dumps(
            {
                "reviewer": {
                    "token_sha256": hashlib.sha256(secret.encode()).hexdigest(),
                    "scopes": ["export"],
                }
            }
        ),
    )
    auth = {"Authorization": "Bearer " + secret}
    calls = []
    monkeypatch.setattr(
        diagnostic, "load_model_profile", lambda _: SimpleNamespace(fingerprint="a" * 64)
    )
    rows = []
    for field in ("title", "price", "cta"):
        node = next(n for n in document["nodes"] if n["role"] == field)
        text = "199.90" if field == "price" else "".join(line["text"] for line in node["lines"])
        x, y = int(node["x"]) + 1, int(node["y"]) + 1
        rows.append({"text": text, "score": 0.9, "bbox": [x, y, x + 1, y + 1]})

    def recognize(path, **_):
        calls.append(path.read_bytes())
        return rows

    rows.append({"text": "", "score": 0.0, "bbox": [0, 0, 1, 1]})
    monkeypatch.setattr(diagnostic, "_recognize_serialized", recognize)
    assert client.post(endpoint, params=query).status_code == 401
    assert (
        client.post(endpoint, params=query | {"png_sha256": "0" * 64}, headers=auth).status_code
        == 409
    )
    assert calls == []
    before = db.read_bytes()
    result = client.post(endpoint, params=query, headers=auth)
    assert result.status_code == 200, result.text
    report = result.json()
    assert calls == [raster.content]
    assert report["unrecognized_zero_confidence_boxes"] == [[0, 0, 1, 1]]
    assert len(report["observations"]) == 3
    assert all(item["status"] == "REGION_MATCH" for item in report["field_checks"])
    assert report["quality_verified"] is report["release_ready"] is report["journaled"] is False
    assert db.read_bytes() == before
    assert client.get("/api/designs/" + document["document_id"]).status_code == 404
    # A reported zero-confidence box inside a visible authored role cannot
    # be dismissed just because a second line matches that role's text.
    price = next(n for n in document["nodes"] if n["role"] == "price")
    x, y = int(price["x"]), int(price["y"])
    for box in ([x + 2, y + 2, x + 3, y + 3], [x - 1, y + 2, x + 1, y + 3]):
        rows[-1]["bbox"] = box
        flagged = client.post(endpoint, params=query, headers=auth).json()
        assert flagged["unrecognized_zero_confidence_boxes"] == [box]
        assert [item["status"] for item in flagged["field_checks"]] == [
            "REGION_MATCH", "REVIEW_REQUIRED", "REGION_MATCH"
        ]
        assert flagged["field_checks"][1]["matched_line_indices"] == []
        assert db.read_bytes() == before
    rows[-1]["bbox"] = [0, 0, 1, 1]
    rows[0]["bbox"] = [0, 0, 1, 1]
    denied = client.post(endpoint, params=query, headers=auth).json()
    assert denied["field_checks"][0]["status"] == "REVIEW_REQUIRED"
    assert denied["release_ready"] is False

    rows[-1]["score"] = 0.5
    assert client.post(endpoint, params=query, headers=auth).status_code == 503

    rows[-1]["score"] = 0.0

    def recognize_then_edit(path, **kwargs):
        captured = recognize(path, **kwargs)
        title = next(n for n in document["nodes"] if n["role"] == "title")
        app.state.design_manager.apply_versioned_commands(
            document["document_id"],
            CommandBatch(
                command_id="during_ocr_edit",
                expected_revision=1,
                actor="user",
                operations=[SetText(op="set_text", node_id=title["node_id"], text="新品 XYZ")],
            ),
            profile=app.state.template_preview_font,
        )
        return captured

    monkeypatch.setattr(diagnostic, "_recognize_serialized", recognize_then_edit)
    stale = client.post(endpoint, params=query, headers=auth)
    assert stale.status_code == 409
    assert "observations" not in stale.json()


def test_wrapped_native_title_matches_only_exact_ordered_in_region_lines():
    from app.designs.models import TextLine, TextNode

    title = TextNode(
        node_id="title",
        role="title",
        x=10,
        y=10,
        width=200,
        height=110,
        font_size=32,
        lines=[
            TextLine(text="合成便携商品", x=20, y=40),
            TextLine(text="年度限时优惠", x=20, y=75),
            TextLine(text="组合装", x=20, y=110),
        ],
    )
    price = TextNode(
        node_id="price",
        role="price",
        x=10,
        y=130,
        width=200,
        height=50,
        lines=[TextLine(text="￥1299.90", x=20, y=160)],
    )
    cta = TextNode(
        node_id="cta",
        role="cta",
        x=10,
        y=190,
        width=200,
        height=50,
        lines=[TextLine(text="马上抢购", x=20, y=220)],
    )
    document = SimpleNamespace(
        nodes=[title, price, cta],
        facts=SimpleNamespace(price=1299.90),
        page=SimpleNamespace(width=300, height=300),
    )
    rows = [
        {"text": "年度限时优惠", "score": 0.97, "bbox": [20, 45, 160, 80]},
        {"text": "￥1299.90", "score": 0.96, "bbox": [20, 138, 150, 175]},
        {"text": "组合装", "score": 0.99, "bbox": [20, 80, 100, 115]},
        {"text": "合成便携商品", "score": 0.93, "bbox": [20, 13, 160, 49]},
        {"text": "马上抢购", "score": 0.99, "bbox": [20, 200, 110, 230]},
    ]
    result = diagnostic.candidate_region_checks(document, rows)
    assert result[0]["status"] == "REGION_MATCH"
    assert result[0]["matched_line_indices"] == [3, 0, 2]
    assert result[1]["matched_line_indices"] == [1]
    assert result[2]["matched_line_indices"] == [4]
    assert diagnostic.candidate_region_checks(
        document, rows, unrecognized_boxes=[[30, 30, 40, 40]]
    )[0]["status"] == "REVIEW_REQUIRED"
    assert diagnostic.candidate_region_checks(
        document, rows, unrecognized_boxes=[[251, 251, 260, 260]]
    )[0]["status"] == "REGION_MATCH"
    from copy import deepcopy

    swapped = deepcopy(rows)
    swapped[0]["bbox"], swapped[3]["bbox"] = swapped[3]["bbox"], swapped[0]["bbox"]
    overlapping = deepcopy(rows)
    overlapping[0]["bbox"] = [20, 14, 160, 50]
    # A smaller OCR observation can be entirely contained by a taller box
    # while its center is far enough away to fool a center-distance check.
    nested_upper = deepcopy(rows)
    nested_upper[3]["bbox"] = [20, 13, 160, 88]
    nested_upper[0]["bbox"] = [20, 66, 160, 80]
    nested_lower = deepcopy(rows)
    nested_lower[0]["bbox"] = [20, 45, 160, 118]
    nested_lower[2]["bbox"] = [20, 100, 100, 110]
    # Small glyph-edge overlap remains accepted, even with unequal heights.
    small_overlap = deepcopy(rows)
    small_overlap[0]["bbox"] = [20, 45, 160, 63]
    assert diagnostic.candidate_region_checks(document, small_overlap)[0][
        "matched_line_indices"
    ] == [3, 0, 2]
    weak = deepcopy(rows)
    weak[0]["score"] = 0.3
    wrong = deepcopy(rows)
    wrong[0]["text"] = "年度限时加价"
    foreign = deepcopy(rows)
    foreign[0]["bbox"] = [211, 45, 250, 80]
    outside_duplicate = rows + [{"text": "年度限时优惠", "score": 0.91, "bbox": [215, 45, 270, 80]}]
    extra = rows + [{"text": "额外", "score": 0.92, "bbox": [20, 50, 40, 73]}]
    for bad in (
        rows[1:],
        swapped,
        overlapping,
        nested_upper,
        nested_lower,
        weak,
        wrong,
        foreign,
        outside_duplicate,
        extra,
        rows + [rows[0]],
    ):
        check = diagnostic.candidate_region_checks(document, bad)[0]
        assert check["status"] == "REVIEW_REQUIRED"
        assert check["matched_line_indices"] == []


def test_optional_cta_absence_is_explicit_but_required_or_present_unmatched_review():
    from app.designs.models import TextLine, TextNode

    title = TextNode(node_id="title", role="title", x=10, y=10, width=200, height=40,
                     lines=[TextLine(text="新品", x=20, y=35)])
    price = TextNode(node_id="price", role="price", x=10, y=60, width=200, height=40,
                     lines=[TextLine(text="￥199.90", x=20, y=85)])
    cta = TextNode(node_id="cta", role="cta", x=10, y=110, width=200, height=40,
                   lines=[TextLine(text="马上抢购", x=20, y=135)])
    doc = SimpleNamespace(nodes=[title, price], facts=SimpleNamespace(price=199.90),
                          page=SimpleNamespace(width=300, height=300))
    rows = [{"text": "新品","score":0.9,"bbox":[20,15,80,40]},
            {"text": "199.90","score":0.9,"bbox":[20,65,80,90]}]
    checks = diagnostic.candidate_region_checks(doc, rows)
    assert [c["status"] for c in checks] == ["REGION_MATCH","REGION_MATCH","OPTIONAL_NOT_PRESENT"]
    assert checks[2] == {"field":"cta","expected":"","status":"OPTIONAL_NOT_PRESENT","matched_line_indices":[]}
    for nodes in ([price], [title], [title, price, cta], [title, price, cta.model_copy(update={"visible":False})]):
        doc.nodes = nodes
        result = diagnostic.candidate_region_checks(doc, rows)
        if cta.role in [n.role for n in nodes]:
            assert result[2]["status"] == "REVIEW_REQUIRED"
        else:
            assert result[2]["status"] == "OPTIONAL_NOT_PRESENT"
            assert result[0 if title not in nodes else 1]["status"] == "REVIEW_REQUIRED"
    doc.nodes = [title, price, cta]
    assert diagnostic.candidate_region_checks(doc, rows+[
        {"text":"马上抢购","score":0.9,"bbox":[20,115,80,140]}])[2]["status"] == "REGION_MATCH"


def test_single_line_native_roles_refuse_conflicting_recognition_in_region():
    from copy import deepcopy

    from app.designs.models import TextLine, TextNode

    roles = [
        ("title", "合成商品", 10, 10),
        ("price", "199.90", 10, 90),
        ("cta", "立即购买", 10, 170),
    ]
    doc = SimpleNamespace(
        nodes=[
            TextNode(node_id=role, role=role, x=x, y=y, width=240, height=70,
                     lines=[TextLine(text=text, x=x+5, y=y+20)])
            for role, text, x, y in roles
        ],
        facts=SimpleNamespace(price=199.90), page=SimpleNamespace(width=400, height=300),
    )
    rows = [
        {"text": text, "score": 0.95, "bbox": [x+5, y+5, x+100, y+25]}
        for role, text, x, y in roles
    ]
    assert all(x["status"] == "REGION_MATCH" for x in diagnostic.candidate_region_checks(doc, rows))
    for idx, (role, _text, x, y) in enumerate(roles):
        for score in (0.95, 0.2):
            wrong = deepcopy(rows)
            wrong.append({
                "text": "159.90" if role == "price" else "错误文案",
                "score": score, "bbox": [x+5, y+40, x+100, y+58],
            })
            checks = diagnostic.candidate_region_checks(doc, wrong)
            assert checks[idx]["status"] == "REVIEW_REQUIRED", (role, score, checks)
            assert all(c["status"] == "REGION_MATCH" for i, c in enumerate(checks) if i != idx)
    # Unrelated neighboring text is not a match but must not poison another role.
    outside = rows + [{"text": "159.90", "score": 0.95, "bbox": [260, 90, 350, 120]}]
    assert all(c["status"] == "REGION_MATCH" for c in diagnostic.candidate_region_checks(doc, outside))


def test_single_line_native_roles_refuse_partial_boundary_conflicts():
    from app.designs.models import TextLine, TextNode

    nodes = [
        TextNode(node_id=role, role=role, x=10, y=y, width=200, height=60,
                 lines=[TextLine(text=text, x=20, y=y+30)])
        for role, text, y in (("title", "新品", 10), ("price", "199.90", 110),
                              ("cta", "立即购买", 210))
    ]
    doc = SimpleNamespace(nodes=nodes, facts=SimpleNamespace(price=199.90),
                          page=SimpleNamespace(width=300, height=320))
    rows = [{"text": node.plain_text, "score": 0.9,
             "bbox": [20, int(node.y)+5, 70, int(node.y)+25]} for node in nodes]
    assert all(c["status"] == "REGION_MATCH" for c in diagnostic.candidate_region_checks(doc, rows))
    for idx, node in enumerate(nodes):
        # A contradictory OCR line is almost wholly in the authored region,
        # but its observed bounding box crosses the lower edge by two pixels.
        partial = rows + [{"text": "159.90" if node.role == "price" else "错误文案",
                           "score": 0.9, "bbox": [20, int(node.y)+40, 80, int(node.y)+62]}]
        checks = diagnostic.candidate_region_checks(doc, partial)
        assert checks[idx]["status"] == "REVIEW_REQUIRED", (node.role, checks)
        assert all(c["status"] == "REGION_MATCH" for i, c in enumerate(checks) if i != idx)
        # Non-intersecting unrelated neighbor remains irrelevant.
        outside = rows + [{"text": "额外文案", "score": 0.9,
                           "bbox": [20, int(node.y)+65, 80, int(node.y)+85]}]
        assert all(c["status"] == "REGION_MATCH"
                   for c in diagnostic.candidate_region_checks(doc, outside))


def test_native_candidate_price_requires_complete_single_amount():
    from app.designs.models import TextLine, TextNode

    price = TextNode(
        node_id="price", role="price", x=10, y=60, width=240, height=70,
        lines=[TextLine(text="¥199.90", x=20, y=90)],
    )
    doc = SimpleNamespace(
        nodes=[price], facts=SimpleNamespace(price=199.90),
        page=SimpleNamespace(width=300, height=300),
    )
    for observed in ("199.90", "¥199.90", "￥ 199.90"):
        checks = diagnostic.candidate_region_checks(
            doc, [{"text": observed, "score": 0.95, "bbox": [20, 65, 220, 120]}]
        )
        assert checks[1]["status"] == "REGION_MATCH", observed
    for observed in (
        "¥1,199.90", "-199.90", "$199.90", "199.90/159.90",
        "199.90¥159.90", "199.90元起", "199.90.5",
    ):
        checks = diagnostic.candidate_region_checks(
            doc, [{"text": observed, "score": 0.95, "bbox": [20, 65, 220, 120]}]
        )
        assert checks[1]["status"] == "REVIEW_REQUIRED", observed
        assert checks[1]["matched_line_indices"] == []
