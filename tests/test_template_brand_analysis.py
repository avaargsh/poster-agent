from evals.template_brand_analysis import case_findings, paired_analysis


def row(baseline, candidate, *, template="hero", overflow=(False, False)):
    return {
        "candidate_template_id": template,
        "baseline_slot_valid": baseline,
        "candidate_slot_valid": candidate,
        "baseline_brand_compliance": baseline,
        "candidate_brand_compliance": candidate,
        "baseline_protected_invariants": baseline,
        "candidate_protected_invariants": candidate,
        "baseline_render_ok": baseline,
        "candidate_render_ok": candidate,
        "baseline_text_overflow": overflow[0],
        "candidate_text_overflow": overflow[1],
    }


def test_pair_transitions_and_delta_use_only_known_pairs():
    rows = [row(False, True), row(True, False), row(True, True), row(False, False)]
    rows.append(row(None, True))
    metric = paired_analysis(rows, comparable_render=True)["overall"]["slot_validity"]
    assert metric == {
        "total": 5,
        "comparable": 4,
        "unknown": 1,
        "both_pass": 1,
        "both_fail": 1,
        "improved": 1,
        "regressed": 1,
        "delta_pp": 0.0,
    }


def test_overflow_is_inverted_and_unknown_is_not_a_pass():
    rows = [row(True, True, overflow=(True, False)), row(True, True, overflow=(None, False))]
    metric = paired_analysis(rows, comparable_render=True)["overall"]["no_text_overflow"]
    assert metric["improved"] == 1
    assert metric["unknown"] == 1
    assert metric["delta_pp"] == 100.0


def test_template_strata_and_render_scope():
    rows = [row(False, True, template="hero"), row(True, False, template="split")]
    report = paired_analysis(rows, comparable_render=False)
    assert report["render_comparable"] is False
    assert "render_success" not in report["overall"]
    assert report["by_candidate_template"]["hero"]["slot_validity"]["delta_pp"] == 100.0
    assert report["by_candidate_template"]["split"]["slot_validity"]["delta_pp"] == -100.0


def test_case_findings_separate_failed_and_unverified_contracts():
    result = case_findings(row(False, True, overflow=(None, False)))
    assert result["baseline_failed_checks"] == (
        "slot_validity;brand_compliance;protected_invariants;render_success"
    )
    assert result["baseline_unverified_checks"] == "no_text_overflow"
    assert result["candidate_failed_checks"] == ""
    assert result["candidate_unverified_checks"] == ""
