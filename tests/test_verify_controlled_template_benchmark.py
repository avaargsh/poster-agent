"""Generated archive contracts; these fixtures are not real benchmark runs."""

import hashlib
import json
import stat
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path

from test_compare_template_benchmarks import pack

from scripts.compare_template_benchmarks import _CASES, _SUMMARY, _rows, _summary
from scripts.controlled_template_benchmark import schedule, summarize
from scripts.run_controlled_template_benchmark import REFERENCE
from scripts.verify_controlled_template_benchmark import verify_archive
from scripts.verify_template_benchmark_reference import _digest, verify

CANDIDATE = "c" * 40
CHECKOUT = "d" * 40
RESULT = "experiment/controlled_summary.json"
RASTER = "experiment/raster_identity.json"


class ControlledArchiveTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        source = self.root / "source.zip"
        source_pin = pack(source)
        with zipfile.ZipFile(source) as zipped:
            self.raw = {name: zipped.read(name).decode() for name in zipped.namelist()}
        self.manifest = self.root / "manifest.json"
        identity = self.identity(REFERENCE).splitlines()
        reference = {
            "schema_version": 1,
            "scope": "synthetic_benchmark_reference_only",
            "source_artifact_id": 1,
            "source_archive_sha256": source_pin,
            "run_identity": identity,
            "cohorts": {},
        }
        for name, prefix in (("regression", ""), ("challenge", "challenge/")):
            rows, times = _rows(self.raw[prefix + _CASES])
            summary, timing = _summary(self.raw[prefix + _SUMMARY], times, name)
            reference["cohorts"][name] = {
                "cases": len(rows),
                "dataset_sha256": summary["dataset_sha256"],
                "rows_sha256": _digest(rows),
                "summary_sha256": _digest(summary),
                "reference_ms": timing,
            }
        self.manifest.write_text(json.dumps(reference))
        self.pin = hashlib.sha256(self.manifest.read_bytes()).hexdigest()
        self.files = {
            "host_identity.txt": (
                f"source={CANDIDATE}\nreference={REFERENCE}\nworkflow_checkout={CHECKOUT}\n"
                "run_id=42\nrun_attempt=1\n"
            ),
            RASTER: '{"schema":1,"error":"fixture"}',
        }
        observations = [(f"warmup-{side}", -1, side) for side in ("reference", "candidate")]
        observations += [
            (f"round-{pair}-{side}", pair, side)
            for pair, sides in enumerate(schedule(2))
            for side in sides
        ]
        measured = []
        for folder, pair, side in observations:
            sha = REFERENCE if side == "reference" else CANDIDATE
            latency = 20 if side == "reference" else 30
            raw = self.raw | {"run_identity.txt": self.identity(sha)}
            for prefix in ("", "challenge/"):
                raw[prefix + _CASES] = raw[prefix + _CASES].replace(",20,", f",{latency},")
                value = json.loads(raw[prefix + _SUMMARY])
                value["pipelines"]["template_brand_candidate"]["render"]["latency_ms"] = {
                    "p50": latency,
                    "p95": latency,
                }
                raw[prefix + _SUMMARY] = json.dumps(value)
            records = self.root / folder
            for name, value in raw.items():
                path = records / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(value)
                self.files[f"experiment/{folder}/records/{name}"] = value
            report = verify(self.manifest, self.pin, records, sha, sha)
            self.files[f"experiment/{folder}/verified_summary.json"] = json.dumps(report)
            for name in ("regression", "challenge"):
                self.files[f"experiment/{folder}/{name}.log"] = "generated test log"
            if pair >= 0:
                measured.append(
                    {
                        "round": pair,
                        "side": side,
                        "verified": True,
                        "cohorts": {
                            name: {str(i): float(latency) for i in range(60)}
                            for name in ("regression", "challenge")
                        },
                    }
                )
        summary = summarize(measured, 2)
        summary.update(
            {
                "execution_mode": "serial_local_subprocesses",
                "warmup": "host_caches_only",
                "reference_source": REFERENCE,
                "candidate_source": CANDIDATE,
            }
        )
        self.files[RESULT] = json.dumps(summary)

    def identity(self, sha):
        return (
            f"checked_out={sha}\nsource={sha}\n"
            + "\n".join(self.raw["run_identity.txt"].splitlines()[2:])
            + "\n"
        )

    def check(self, *, duplicate=False, symlink=False, **kwargs):
        archive = self.root / "controlled.zip"
        with zipfile.ZipFile(archive, "w") as zipped:
            for name, value in self.files.items():
                entry = zipfile.ZipInfo(name)
                if symlink and name == RESULT:
                    entry.create_system = 3
                    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                zipped.writestr(entry, value)
            if duplicate:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", UserWarning)
                    zipped.writestr(RESULT, self.files[RESULT])
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        options = {
            "candidate": CANDIDATE,
            "checkout": CHECKOUT,
            "run_id": 42,
            "attempt": 1,
        }
        pin = kwargs.pop("archive_sha256", digest)
        return verify_archive(archive, pin, self.manifest, self.pin, **(options | kwargs))

    def test_valid_archive_recomputes_pairing(self):
        report = self.check(require_raster_identity=True)
        self.assertEqual(report["matched_recorded_png_hash_fields"], 1440)
        self.assertEqual(report["verified_observations_including_warmups"], 6)
        for name in ("regression", "challenge"):
            self.assertEqual(report["cohorts"][name]["paired_count"], 120)
            self.assertEqual(report["cohorts"][name]["ratio_p50"], 1.5)
            self.assertEqual(report["cohorts"][name]["ratio_p95"], 1.5)
        self.assertFalse(report["common_host_verified"])
        self.assertFalse(report["timing_is_release_gate"])

    def test_legacy_archive_explicitly_reports_no_raster_diagnostics(self):
        del self.files[RASTER]
        self.assertFalse(self.check()["raster_diagnostics_present"])
        with self.assertRaisesRegex(ValueError, "missing raster"):
            self.check(require_raster_identity=True)

    def test_wrong_archive_and_run_identity_rejected(self):
        for kwargs in ({"archive_sha256": "0" * 64}, {"run_id": 43}, {"attempt": 2}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.check(**kwargs)

    def test_incomplete_extra_duplicate_and_symlink_members_rejected(self):
        original = self.files.pop(RESULT)
        with self.assertRaises(ValueError):
            self.check()
        self.files[RESULT] = original
        self.files["experiment/home/private"] = "not evidence"
        with self.assertRaises(ValueError):
            self.check()
        del self.files["experiment/home/private"]
        with self.assertRaises(ValueError):
            self.check(duplicate=True)
        with self.assertRaises(ValueError):
            self.check(symlink=True)

    def test_warmup_drift_rejected_even_when_summary_unchanged(self):
        key = "experiment/warmup-reference/records/" + _CASES
        self.files[key] = self.files[key].replace("a" * 64, "b" * 64, 1)
        with self.assertRaisesRegex(ValueError, "non-latency"):
            self.check()

    def test_per_observation_report_and_final_summary_rejected(self):
        key = "experiment/round-0-candidate/verified_summary.json"
        original = self.files[key]
        changed = json.loads(original)
        changed["matched_png_hash_fields"] = 0
        self.files[key] = json.dumps(changed)
        with self.assertRaisesRegex(ValueError, "per-observation"):
            self.check()
        self.files[key] = original
        summary = json.loads(self.files[RESULT])
        summary["cohorts"]["challenge"]["ratio_p50"] = 0.9
        self.files[RESULT] = json.dumps(summary)
        with self.assertRaisesRegex(ValueError, "controlled summary"):
            self.check()
