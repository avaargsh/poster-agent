from evals.template_brand_profile import deterministic_rows, profile_call


def test_profile_preserves_workload_result_and_records_function_calls():
    def work():
        return sum(range(100))

    result, report = profile_call(work)
    assert result == 4950
    assert report["scope"] == "separate_instrumented_repeat"
    assert report["total_calls"] > 0
    assert any(row["function"] == "work" and row["calls"] == 1 for row in report["top_cumulative"])


def test_repeatability_excludes_only_latency_fields():
    report = {"rows": [{"case_id": "A", "candidate_latency_ms": 1, "candidate_png_sha256": "abc"}]}
    assert deterministic_rows(report) == [{"case_id": "A", "candidate_png_sha256": "abc"}]
