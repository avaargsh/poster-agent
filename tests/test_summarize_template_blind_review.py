import csv
import json

import pytest

from scripts.summarize_template_blind_review import (
    BOUND_FIELDS,
    FIELDS,
    InvalidReview,
    derive_pack_id,
    main,
    read_key,
    summarize,
)
from scripts.summarize_template_blind_review import (
    read_ballot as strict_read_ballot,
)


def read_ballot(path, cases):
    return strict_read_ballot(path, cases, allow_legacy_unbound=True)


@pytest.fixture
def key(tmp_path):
    f = tmp_path / "key.json"
    f.write_text(
        json.dumps(
            {
                "cases": [
                    {
                        "case": case_id,
                        "source_case": f"fixture-{case_id}",
                        "layout": "fixture-square",
                        "images": {"A": {"pipeline": a}, "B": {"pipeline": b}},
                    }
                    for case_id, a, b in [
                        ("P01", "candidate", "baseline"),
                        ("P02", "baseline", "candidate"),
                    ]
                ]
            }
        )
    )
    return f


def make_row(case_id, choice, score_a=5, score_b=3):
    row = {f: "" for f in FIELDS}
    row.update(case_id=case_id, preference=choice)
    if choice != "SKIP":
        for metric in ("title", "price", "CTA", "composition"):
            row[f"{metric}_A"], row[f"{metric}_B"] = score_a, score_b
        row["edits_needed_A"], row["edits_needed_B"] = 0, 2
    return row


def write_sheet(path, rows, fields=FIELDS):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return path


def test_unblind_each_case_avoid_pooling_skips_and_keep_notes_private(key, tmp_path):
    cases, fingerprint, _ = read_key(key)
    a = make_row("P01", "A")
    a["notes"] = "PERSONAL_COMMENT_DO_NOT_EXPORT"
    second = make_row("P02", "B", 4, 5)
    second["edits_needed_B"] = ""
    one = write_sheet(tmp_path / "one.csv", [a, second])
    two = write_sheet(tmp_path / "two.csv", [make_row("P01", "SKIP"), make_row("P02", "TIE", 5, 4)])
    data = summarize(cases, [read_ballot(s, cases) for s in (one, two)])
    assert len(fingerprint) == 64
    assert data["votes"] == {"baseline": 0, "candidate": 2, "tie": 1, "skip": 1}
    assert data["candidate_minus_baseline"]["title"] == {
        "rated_cases": 2,
        "case_weighted_delta": 1.0,
    }
    assert data["by_case"]["P02"]["candidate_minus_baseline"]["edits_needed"]["rated_pairs"] == 1
    assert data["candidate_minus_baseline"]["edits_needed"]["case_weighted_delta"] == 0
    assert "PERSONAL_COMMENT" not in json.dumps(data)


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"title_A": "6"}, "invalid title_A"),
        ({"price_B": ""}, "invalid price_B"),
        ({"edits_needed_A": "-1"}, "invalid edits_needed_A"),
        ({"preference": "NONE"}, "preference"),
        ({"preference": "SKIP"}, "skipped case"),
        ({"case_id": "Q99"}, "unknown or duplicate"),
    ],
)
def test_invalid_score_and_case_identity_rejected(key, tmp_path, overrides, match):
    cases, _, _ = read_key(key)
    a = make_row("P01", "A") | overrides
    f = write_sheet(tmp_path / "bad.csv", [a, make_row("P02", "SKIP")])
    with pytest.raises(InvalidReview, match=match):
        read_ballot(f, cases)


def test_missing_duplicate_and_wrong_header_are_not_guessed(key, tmp_path):
    cases, _, _ = read_key(key)
    f = tmp_path / "bad.csv"
    a = make_row("P01", "A")
    with pytest.raises(InvalidReview, match="missing"):
        read_ballot(write_sheet(f, [a]), cases)
    with pytest.raises(InvalidReview, match="duplicate"):
        read_ballot(write_sheet(f, [a, a]), cases)
    with pytest.raises(InvalidReview, match="columns"):
        read_ballot(write_sheet(f, [a], fields=FIELDS[:-1]), cases)


def test_reveal_key_requires_opposite_methods_and_unique_json(key):
    content = json.loads(key.read_text())
    content["cases"][0]["images"]["B"]["pipeline"] = "candidate"
    key.write_text(json.dumps(content))
    with pytest.raises(InvalidReview, match="one baseline"):
        read_key(key)
    key.write_text('{"cases":[],"cases":[]}')
    with pytest.raises(InvalidReview, match="duplicate JSON"):
        read_key(key)


def test_cli_does_not_write_on_invalid_input_or_overwrite_report(key, tmp_path, monkeypatch):
    f = tmp_path / "s.csv"
    output = tmp_path / "summary.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "tool",
            "--key",
            str(key),
            "--review",
            str(f),
            "--output",
            str(output),
            "--allow-legacy-unbound",
        ],
    )
    write_sheet(f, [make_row("P01", "A")])
    with pytest.raises(SystemExit) as rejected:
        main()
    assert rejected.value.code == 2 and not output.exists()
    write_sheet(f, [make_row("P01", "A"), make_row("P02", "SKIP")])
    main()
    result = json.loads(output.read_text())
    assert result["votes"]["candidate"] == 1
    assert result["votes"]["skip"] == 1
    with pytest.raises(SystemExit) as rejected:
        main()
    assert rejected.value.code == 2 and json.loads(output.read_text()) == result


def test_batch_id_verifies_exact_a_b_assignment_and_rejects_cross_pack(key, tmp_path):
    payload = json.loads(key.read_text())
    payload.update(source_tree="0" * 40, pack_nonce="1" * 32)
    for i, row in enumerate(payload["cases"]):
        for j, side in enumerate(("A", "B")):
            row["images"][side]["display_png"] = str(i * 2 + j) * 64
    payload["pack_id"] = derive_pack_id(payload)
    key.write_text(json.dumps(payload))
    cases, _, pack_id = read_key(key)
    a, b = make_row("P01", "A"), make_row("P02", "SKIP")
    sheet = write_sheet(
        tmp_path / "bound.csv",
        [a | {"pack_id": pack_id}, b | {"pack_id": pack_id}],
        fields=BOUND_FIELDS,
    )
    assert strict_read_ballot(sheet, cases, pack_id=pack_id)["P02"]["choice"] == "SKIP"
    wrong = dict(payload, pack_nonce="2" * 32)
    wrong_id = derive_pack_id(wrong)
    with pytest.raises(InvalidReview, match="wrong review pack"):
        strict_read_ballot(sheet, cases, pack_id=wrong_id)
    with pytest.raises(InvalidReview, match="committed reveal key"):
        strict_read_ballot(sheet, cases)
    payload["cases"][0]["images"]["A"], payload["cases"][0]["images"]["B"] = (
        payload["cases"][0]["images"]["B"],
        payload["cases"][0]["images"]["A"],
    )
    key.write_text(json.dumps(payload))
    with pytest.raises(InvalidReview, match="pack commitment"):
        read_key(key)


def test_unbound_sheet_requires_explicit_legacy_opt_in(key, tmp_path):
    cases, _, pack_id = read_key(key)
    sheet = write_sheet(tmp_path / "legacy.csv", [make_row("P01", "A"), make_row("P02", "SKIP")])
    with pytest.raises(InvalidReview, match="allow-legacy-unbound"):
        strict_read_ballot(sheet, cases, pack_id=pack_id)
    assert strict_read_ballot(sheet, cases, allow_legacy_unbound=True)["P01"]["choice"] == "A"
