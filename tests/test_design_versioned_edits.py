"""Real SQLite V3 revision creation and restoration; legacy paths remain isolated."""

from __future__ import annotations

import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO

import pytest
from fontTools.ttLib import TTFont
from test_design_brand_preview_api import configured as configured
from test_design_branded_composite import brand_face as brand_face
from test_design_branded_composite import kit as kit
from test_design_branded_composite import profile as profile
from test_design_native_template_candidate import confirmed_case as confirmed_case
from test_design_template_preview_api import _case
from test_design_template_preview_api import local_client as local_client

from app.designs.brand_registry import BrandRegistry, BrandRegistryUnavailable
from app.designs.commands import (
    CommandBatch,
    Redo,
    RestoreRevision,
    SetNodeLock,
    SetPrice,
    SetStyle,
    SetText,
    TransformNode,
)
from app.designs.errors import (
    IdempotencyConflictError,
    InvalidCommandError,
    LockedNodeError,
    NotFoundError,
    RevisionConflictError,
    StorageError,
)
from app.designs.font_profile import FontProfile
from app.designs.poster_composite import compose_branded_template_png
from app.designs.service import DesignManager
from app.designs.slot_binding import inputs_for_product
from app.designs.template_catalog import builtin_catalog


def batch(command_id, revision, operation):
    return CommandBatch(
        command_id=command_id, expected_revision=revision, actor="user", operations=[operation]
    )


def title_node(doc):
    return next(node for node in doc.nodes if node.role == "title")


def test_title_edit_restore_replay_and_reopen(confirmed_case):
    manager, args, preview, registry = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    create = batch(
        "title_edit_001", 1, SetText(node_id=title_node(root).node_id, text="新品 XYZ XYZ")
    )
    result = manager.apply_versioned_commands(root.document_id, create, profile=args["profile"])
    assert not result.replayed
    edited = result.revision.document
    assert edited.document_id == root.document_id and edited.revision == 2
    assert title_node(edited).plain_text == "新品 XYZ XYZ"
    assert [n for n in edited.nodes if n.role != "title"] == [
        n for n in root.nodes if n.role != "title"
    ]
    assert result.revision.preview.png != preview.poster.png
    repository = manager.repository()
    assert repository.get_versioned_candidate(root.document_id) == root
    assert repository.read_versioned_candidate_preview(root.document_id).png == preview.poster.png
    assert repository.get_versioned_revision(root.document_id).document == edited
    restored = manager.apply_versioned_commands(
        root.document_id,
        batch("restore_0001", 2, RestoreRevision(revision=1)),
        profile=args["profile"],
    ).revision
    assert restored.document == root.model_copy(update={"revision": 3})
    assert restored.preview.png == preview.poster.png
    assert manager.apply_versioned_commands(
        root.document_id, create, profile=args["profile"]
    ).replayed
    assert repository.get_versioned_revision(root.document_id).document.revision == 3
    with pytest.raises(NotFoundError):
        repository.approval_target(root.document_id)
    manager.close()
    reopened = DesignManager(manager.db_path, manager.asset_dir, brand_registry=registry)
    try:
        assert reopened.repository().get_versioned_revision(root.document_id, 2) == result.revision
        assert reopened.repository().get_versioned_revision(root.document_id) == restored
    finally:
        reopened.close()


def edit_counts(manager):
    with sqlite3.connect(manager.db_path) as db:
        return (
            db.execute("SELECT count(*) FROM design_versioned_edits").fetchone()[0],
            db.execute("SELECT count(*) FROM design_versioned_edit_heads").fetchone()[0],
        )


@pytest.mark.parametrize("template_index", range(6))
@pytest.mark.parametrize("cta", ["立即选购", None])
def test_every_template_uses_exact_measured_copy(confirmed_case, template_index, cta):
    manager, args, _, _ = confirmed_case
    catalog = builtin_catalog()
    pin = catalog.bindings()[template_index]
    kit = manager.brand_registry().resolve(args["brand_pin"]).kit
    raw = args["product_bytes"]
    facts = inputs_for_product(args["title"], args["price"], raw, cta)
    initial = compose_branded_template_png(
        catalog, pin, facts, raw, args["profile"], kit=kit, brand_pin=kit.binding
    )
    root = manager.create_confirmed_template_candidate(
        **(
            args
            | {"template_pin": pin, "cta": cta, "expected_preview_sha256": initial.receipt_sha256}
        )
    )
    text = "新品 ABC XYZ ABC XYZ"
    result = manager.apply_versioned_commands(
        root.document_id,
        batch("edit_all_0001", 1, SetText(node_id=title_node(root).node_id, text=text)),
        profile=args["profile"],
    ).revision
    expected = compose_branded_template_png(
        catalog,
        pin,
        inputs_for_product(text, args["price"], raw, cta),
        raw,
        args["profile"],
        kit=kit,
        brand_pin=kit.binding,
    )
    assert result.preview.png == expected.poster.png
    assert result.preview.receipt.preview_sha256 == expected.receipt_sha256
    assert result.preview.receipt.layout_plan_sha256 == expected.poster.layout_plan.plan_sha256
    title = title_node(result.document)
    plan = next(item.layout for item in expected.poster.layout_plan.text if item.role == "title")
    assert title.plain_text == text and title.font_size == plan.font_size
    assert [(line.text, line.x, line.y) for line in title.lines] == [
        (line.text, line.x, line.baseline) for line in plan.lines
    ]
    assert [n for n in root.nodes if n.role != "title"] == [
        n for n in result.document.nodes if n.role != "title"
    ]
    assert result.document.source == root.source
    assert edit_counts(manager) == (1, 1)


@pytest.mark.parametrize(
    "kind",
    [
        "price",
        "cta",
        "product",
        "unknown_node",
        "style",
        "geometry",
        "unlock",
        "set_price",
        "agent",
        "multi_op",
        "redo",
        "long",
        "unsupported_glyph",
        "same_text",
        "restore_current",
        "restore_future",
        "different_font",
    ],
)
def test_unsupported_edits_make_no_writes(confirmed_case, profile, kind):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    by_role = {node.role: node for node in root.nodes}
    title = title_node(root)
    op = SetText(node_id=title.node_id, text="新品 XYZ")
    if kind in ("price", "cta", "product"):
        op = SetText(node_id=by_role[kind].node_id, text="新品 XYZ")
    elif kind == "unknown_node":
        op = SetText(node_id="unknown_node", text="新品 XYZ")
    elif kind == "style":
        op = SetStyle(node_id=title.node_id, color="#000000")
    elif kind == "geometry":
        op = TransformNode(node_id=title.node_id, x=0)
    elif kind == "unlock":
        op = SetNodeLock(node_id=by_role["price"].node_id, locked=False)
    elif kind == "set_price":
        op = SetPrice(price=Decimal("9.99"), source_text="99")
    elif kind == "redo":
        op = Redo()
    elif kind == "long":
        op = SetText(node_id=title.node_id, text="新" * 36)
    elif kind == "unsupported_glyph":
        op = SetText(node_id=title.node_id, text="新品 ☃")
    elif kind == "same_text":
        op = SetText(node_id=title.node_id, text=title.plain_text)
    elif kind in ("restore_current", "restore_future"):
        op = RestoreRevision(revision=1 if kind == "restore_current" else 2)
    request = batch("reject_edit_01", 1, op)
    if kind == "agent":
        request = request.model_copy(update={"actor": "agent"})
    elif kind == "multi_op":
        request = request.model_copy(update={"operations": [op, op]})
    with pytest.raises((InvalidCommandError, LockedNodeError)):
        manager.apply_versioned_commands(
            root.document_id,
            request,
            profile=profile if kind == "different_font" else args["profile"],
        )
    assert edit_counts(manager) == (0, 0)
    assert manager.repository().get_versioned_revision(root.document_id).document == root


def test_replay_stale_conflict_and_concurrent_head(confirmed_case):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    node = title_node(root)
    a = batch("parallel_id01", 1, SetText(node_id=node.node_id, text="新品 XYZ"))
    b = batch("parallel_id02", 1, SetText(node_id=node.node_id, text="新品 XYZ ABC"))

    def execute(request):
        try:
            return request, manager.apply_versioned_commands(
                root.document_id, request, profile=args["profile"]
            )
        except RevisionConflictError:
            return request, None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(execute, (a, b)))
    winner, committed = next((r, v) for r, v in outcomes if v is not None)
    loser = next(r for r, v in outcomes if v is None)
    assert edit_counts(manager) == (1, 1)
    with ThreadPoolExecutor(max_workers=4) as pool:
        replayed = list(pool.map(lambda _: execute(winner)[1], range(4)))
    assert all(r.replayed and r.revision == committed.revision for r in replayed)
    with pytest.raises(IdempotencyConflictError):
        manager.apply_versioned_commands(
            root.document_id,
            loser.model_copy(update={"command_id": winner.command_id}),
            profile=args["profile"],
        )
    with pytest.raises(RevisionConflictError):
        manager.apply_versioned_commands(root.document_id, loser, profile=args["profile"])
    assert edit_counts(manager) == (1, 1)


def test_failed_head_write_rolls_back_revision_and_retry(confirmed_case):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    req = batch("atomic_edit_01", 1, SetText(node_id=title_node(root).node_id, text="新品 XYZ"))
    with sqlite3.connect(manager.db_path) as db:
        db.execute("""CREATE TRIGGER reject_head BEFORE INSERT ON design_versioned_edit_heads
                      BEGIN SELECT RAISE(ABORT, 'test head failure'); END""")
    with pytest.raises(StorageError):
        manager.apply_versioned_commands(root.document_id, req, profile=args["profile"])
    assert edit_counts(manager) == (0, 0)
    assert manager.repository().get_versioned_revision(root.document_id).document == root
    with sqlite3.connect(manager.db_path) as db:
        db.execute("DROP TRIGGER reject_head")
    assert (
        manager.apply_versioned_commands(
            root.document_id, req, profile=args["profile"]
        ).revision.document.revision
        == 2
    )
    assert edit_counts(manager) == (1, 1)


@pytest.mark.parametrize(
    "mutation",
    ["head_missing", "head_digest", "row_missing", "parent", "png", "request", "receipt", "spec"],
)
def test_corrupt_revision_stops_read_and_new_edit(confirmed_case, mutation):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    req = batch("corrupt_edit1", 1, SetText(node_id=title_node(root).node_id, text="新品 XYZ"))
    manager.apply_versioned_commands(root.document_id, req, profile=args["profile"])
    with sqlite3.connect(manager.db_path) as db:
        if mutation == "head_missing":
            db.execute("DELETE FROM design_versioned_edit_heads")
        elif mutation == "head_digest":
            db.execute("UPDATE design_versioned_edit_heads SET binding_sha256=?", ("0" * 64,))
        elif mutation == "row_missing":
            db.execute("DELETE FROM design_versioned_edits")
        elif mutation == "parent":
            db.execute("UPDATE design_versioned_edits SET parent_binding_sha256=?", ("0" * 64,))
        elif mutation == "png":
            db.execute("UPDATE design_versioned_edits SET png=?", (b"bad png",))
        elif mutation == "request":
            db.execute(
                "UPDATE design_versioned_edits SET request_json=?",
                (req.model_copy(update={"actor": "agent"}).model_dump_json(),),
            )
        elif mutation == "receipt":
            db.execute("UPDATE design_versioned_edits SET receipt_json='{}'")
        elif mutation == "spec":
            db.execute("UPDATE design_versioned_edits SET spec_digest=?", ("0" * 64,))
    with pytest.raises(StorageError):
        manager.repository().get_versioned_revision(root.document_id)
    with pytest.raises(StorageError):
        manager.apply_versioned_commands(root.document_id, req, profile=args["profile"])
    new = batch("after_corrupt", 2, SetText(node_id=title_node(root).node_id, text="新品 ABC XYZ"))
    with pytest.raises(StorageError):
        manager.apply_versioned_commands(root.document_id, new, profile=args["profile"])
    assert manager.repository().get_versioned_candidate(root.document_id) == root


def test_exact_historical_restore_after_two_edits(confirmed_case):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    node = title_node(root)
    first = manager.apply_versioned_commands(
        root.document_id,
        batch("edit_first01", 1, SetText(node_id=node.node_id, text="新品 XYZ")),
        profile=args["profile"],
    ).revision
    second = manager.apply_versioned_commands(
        root.document_id,
        batch("edit_next001", 2, SetText(node_id=node.node_id, text="新品 ABC XYZ")),
        profile=args["profile"],
    ).revision
    restored = manager.apply_versioned_commands(
        root.document_id,
        batch("restored_002", 3, RestoreRevision(revision=2)),
        profile=args["profile"],
    ).revision
    assert restored.restored_from == 2
    assert restored.document == first.document.model_copy(update={"revision": 4})
    assert restored.preview == first.preview and restored.binding_sha256 != first.binding_sha256
    assert manager.repository().get_versioned_revision(root.document_id, 3) == second
    assert manager.repository().get_versioned_revision(root.document_id) == restored


def test_unconfirmed_candidate_and_legacy_document_cannot_enter_edit_store(confirmed_case):
    manager, args, _, registry = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    repository = manager.repository()
    bare = repository.create_versioned_candidate(
        root,
        catalog=builtin_catalog(),
        brand_registry=registry,
        assets={root.asset_refs[0].asset_id: args["product_bytes"]},
    )
    request = batch("bare_edit_001", 1, SetText(node_id=title_node(root).node_id, text="新品 XYZ"))
    with pytest.raises(InvalidCommandError, match="VERSIONED_PREVIEW_REQUIRED"):
        manager.apply_versioned_commands(bare.document_id, request, profile=args["profile"])
    legacy = repository.create(
        title="新品", price=Decimal("129.00"), product_bytes=args["product_bytes"]
    )
    with pytest.raises(NotFoundError):
        manager.apply_versioned_commands(legacy.document_id, request, profile=args["profile"])
    assert edit_counts(manager) == (0, 0)


def test_new_edit_requires_current_registry_but_historical_read_and_replay_do_not(confirmed_case):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    request = batch("registry_edit1", 1, SetText(node_id=title_node(root).node_id, text="新品 XYZ"))
    original = manager.apply_versioned_commands(root.document_id, request, profile=args["profile"])
    manager.close()
    reopened = DesignManager(manager.db_path, manager.asset_dir, brand_registry=BrandRegistry())
    try:
        assert reopened.repository().get_versioned_revision(root.document_id) == original.revision
        assert reopened.apply_versioned_commands(
            root.document_id, request, profile=args["profile"]
        ).replayed
        with pytest.raises(InvalidCommandError):
            reopened.apply_versioned_commands(
                root.document_id,
                batch(
                    "registry_edit2",
                    2,
                    SetText(node_id=title_node(root).node_id, text="新品 XYZ ABC"),
                ),
                profile=args["profile"],
            )
    finally:
        reopened.close()


def test_corrupt_historical_link_stops_head_read(confirmed_case):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    node = title_node(root)
    for index, text in enumerate(("新品 XYZ", "新品 ABC XYZ", "新品 XYZ ABC"), start=1):
        manager.apply_versioned_commands(
            root.document_id,
            batch(f"historical_{index:02d}", index, SetText(node_id=node.node_id, text=text)),
            profile=args["profile"],
        )
    with sqlite3.connect(manager.db_path) as db:
        db.execute(
            "UPDATE design_versioned_edits SET parent_binding_sha256=? WHERE revision=2",
            ("0" * 64,),
        )
    with pytest.raises(StorageError, match="parent chain"):
        manager.repository().get_versioned_revision(root.document_id)


def test_history_limit_preserves_replay_without_pruning(confirmed_case, monkeypatch):
    import app.designs.repository as storage

    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    node = title_node(root)
    monkeypatch.setattr(storage, "MAX_VERSIONED_REVISIONS", 2)
    command = batch("limit_edit_001", 1, SetText(node_id=node.node_id, text="新品 XYZ"))
    first = manager.apply_versioned_commands(root.document_id, command, profile=args["profile"])
    with pytest.raises(InvalidCommandError, match="VERSIONED_HISTORY_LIMIT"):
        manager.apply_versioned_commands(
            root.document_id,
            batch("limit_edit_002", 2, SetText(node_id=node.node_id, text="新品 ABC XYZ")),
            profile=args["profile"],
        )
    replay = manager.apply_versioned_commands(root.document_id, command, profile=args["profile"])
    assert replay.replayed and replay.revision == first.revision
    assert manager.repository().get_versioned_revision(root.document_id, 1).document == root
    assert edit_counts(manager) == (1, 1)


def test_new_edit_rejects_same_logical_face_with_different_physical_bytes(confirmed_case):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    face = args["profile"]
    with TTFont(BytesIO(face.data)) as font:
        font["name"].setName("Metadata changed only", 3, 3, 1, 1033)
        stream = BytesIO()
        font.save(stream)
    data = stream.getvalue()
    alternate = FontProfile(data, hashlib.sha256(data).hexdigest(), 0, face.family, face.weight)
    assert alternate.fingerprint != face.fingerprint
    request = batch("physical_font1", 1, SetText(node_id=title_node(root).node_id, text="新品 XYZ"))
    with pytest.raises(InvalidCommandError, match="VERSIONED_EDIT_PROFILE_CHANGED"):
        manager.apply_versioned_commands(root.document_id, request, profile=alternate)
    assert edit_counts(manager) == (0, 0)


def test_restore_to_corrupted_historical_png_is_atomic(confirmed_case):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    node_id = title_node(root).node_id
    for index, text in enumerate(("新品 XYZ", "新品 XYZ ABC"), start=1):
        manager.apply_versioned_commands(
            root.document_id,
            batch(f"old_target_{index:02d}", index, SetText(node_id=node_id, text=text)),
            profile=args["profile"],
        )
    with sqlite3.connect(manager.db_path) as db:
        db.execute("UPDATE design_versioned_edits SET png=? WHERE revision=2", (b"bad png",))
    before = manager.repository().get_versioned_revision(root.document_id)
    with pytest.raises(StorageError):
        manager.apply_versioned_commands(
            root.document_id,
            batch("restore_bad01", 3, RestoreRevision(revision=2)),
            profile=args["profile"],
        )
    assert manager.repository().get_versioned_revision(root.document_id) == before
    assert edit_counts(manager) == (2, 1)


def test_real_http_preview_edit_receipt_and_legacy_write_isolation(
    configured, local_client, product_bytes
):
    policy, _ = configured
    client, _, _ = local_client
    options = client.get("/api/design-templates/brand-preview").json()
    url, request = _case(client, product_bytes)
    request.update(
        title="新品 ABC",
        cta="立即选购",
        brand=policy.pin.model_dump(mode="json"),
        font_fingerprint=options["font_fingerprint"],
    )
    url = url.replace("preview.svg", "brand-preview.png")
    original = client.post(url, json=request)
    assert original.status_code == 200
    changed = client.post(url, json=request | {"title": "新品 XYZ ABC"})
    assert changed.status_code == 200
    manager = client.app.state.design_manager
    profile = client.app.state.template_preview_font
    pin = next(pin for pin in builtin_catalog().bindings() if pin.digest == request["digest"])
    root = manager.create_confirmed_template_candidate(
        template_pin=pin,
        brand_pin=policy.pin,
        title=request["title"],
        price=Decimal(request["price"]),
        product_bytes=product_bytes,
        cta=request["cta"],
        profile=profile,
        expected_preview_sha256=original.headers["x-preview-candidate-sha256"],
    )
    command = batch(
        "http_legacy_01", 1, SetText(node_id=title_node(root).node_id, text="新品 XYZ ABC")
    )
    legacy = f"/api/designs/{root.document_id}"
    assert (
        client.post(legacy + "/commands", json=command.model_dump(mode="json")).status_code == 404
    )
    assert edit_counts(manager) == (0, 0)
    edited = manager.apply_versioned_commands(root.document_id, command, profile=profile).revision
    assert edited.preview.png == changed.content
    assert edited.preview.receipt.preview_sha256 == changed.headers["x-preview-candidate-sha256"]
    assert client.get(legacy).status_code == 404
    assert (
        client.post(legacy + "/commands", json=command.model_dump(mode="json")).status_code == 404
    )
    assert edit_counts(manager) == (1, 1)


def test_unavailable_registry_replays_committed_edit_but_rejects_new_write(confirmed_case):
    manager, args, _, _ = confirmed_case
    root = manager.create_confirmed_template_candidate(**args)
    node_id = title_node(root).node_id
    request = batch("unavailable_01", 1, SetText(node_id=node_id, text="新品 XYZ"))
    committed = manager.apply_versioned_commands(
        root.document_id, request, profile=args["profile"]
    )
    manager.close()

    # None is the startup state when the configured registry failed to load.
    # An empty but valid registry is a different condition.
    reopened = DesignManager(manager.db_path, manager.asset_dir, brand_registry=None)
    try:
        with pytest.raises(BrandRegistryUnavailable):
            reopened.brand_registry()
        replay = reopened.apply_versioned_commands(
            root.document_id, request, profile=args["profile"]
        )
        assert replay.replayed and replay.revision == committed.revision
        with pytest.raises(IdempotencyConflictError):
            reopened.apply_versioned_commands(
                root.document_id,
                request.model_copy(
                    update={"operations": [SetText(node_id=node_id, text="新品 ABC XYZ")]}
                ),
                profile=args["profile"],
            )
        with pytest.raises(BrandRegistryUnavailable):
            reopened.apply_versioned_commands(
                root.document_id,
                batch("unavailable_02", 2, SetText(node_id=node_id, text="新品 ABC XYZ")),
                profile=args["profile"],
            )
        assert reopened.repository().get_versioned_revision(root.document_id) == committed.revision
        assert edit_counts(reopened) == (1, 1)
    finally:
        reopened.close()
