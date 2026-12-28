"""Generated pairs exercise the descriptive tail analysis without rendering."""

import copy
import unittest

from scripts.analyze_controlled_template_tail import analyze_round


class ChallengeTailTest(unittest.TestCase):
    def setUp(self):
        self.reference = [
            {
                "case_id": f"case-{i:02d}",
                "challenge_cohort": f"cohort-{i % 5}",
                "candidate_template_id": f"template-{i % 6}",
                "variant": "A" if i % 2 == 0 else "B",
                "baseline_latency_ms": "10",
                "candidate_latency_ms": "20",
            }
            for i in range(60)
        ]
        self.candidate = copy.deepcopy(self.reference)
        for i, row in enumerate(self.candidate):
            row["baseline_latency_ms"] = "12"
            row["candidate_latency_ms"] = "30" if i < 6 else "10"

    def test_pair_by_identity_and_describe_both_lanes(self):
        result = analyze_round(self.reference, list(reversed(self.candidate)))
        candidate = result["all_pairs"]["candidate"]
        baseline = result["all_pairs"]["baseline"]
        self.assertEqual(candidate["paired_count"], 60)
        self.assertEqual(candidate["ratio_p50"], 0.5)
        self.assertEqual(candidate["ratio_p95"], 1.5)
        self.assertEqual(candidate["slower_pairs"], 6)
        self.assertEqual(baseline["ratio_p50"], 1.2)
        self.assertEqual(baseline["slower_pairs"], 60)
        groups = result["groups"]
        self.assertEqual(groups["variant"]["A"]["candidate"]["paired_count"], 30)
        template = groups["candidate_template_id"]["template-0"]["candidate"]
        self.assertEqual(template["slower_pairs"], 1)
        tail = result["worst_candidate_pairs"]
        self.assertEqual([item["case_id"] for item in tail], [f"case-{i:02d}" for i in range(5)])
        self.assertEqual(tail[0]["candidate_reference_ms"], 20)
        self.assertEqual(tail[0]["candidate_candidate_ms"], 30)

    def test_reject_missing_duplicate_or_changed_identity(self):
        for defect in ("missing", "duplicate", "different", "group", "blank"):
            rows = copy.deepcopy(self.candidate)
            if defect == "missing":
                rows.pop()
            elif defect == "duplicate":
                rows[0]["case_id"] = rows[1]["case_id"]
            elif defect == "different":
                rows[0]["case_id"] = "not-reference"
            elif defect == "group":
                rows[0]["challenge_cohort"] = "other"
            else:
                rows[0]["variant"] = ""
            with self.subTest(defect=defect), self.assertRaises(ValueError):
                analyze_round(self.reference, rows)

    def test_reject_invalid_latencies_in_either_lane(self):
        for field in ("baseline_latency_ms", "candidate_latency_ms"):
            for invalid in ("0", "-1", "nan", "inf", "not-a-number"):
                rows = copy.deepcopy(self.candidate)
                rows[0][field] = invalid
                with self.subTest(field=field, invalid=invalid), self.assertRaises(ValueError):
                    analyze_round(self.reference, rows)
