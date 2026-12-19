"""Run trusted, clean pinned worktrees serially using one local interpreter.

Warmups populate host caches, not resident Python processes. Timing remains
observational; this is not a sandbox or independent host attestation.
"""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from scripts.controlled_template_benchmark import schedule, summarize

REFERENCE = "d1893d94cb8cabe69a95ebe6f4410f52345f17fa"
PIN = "01ff51b44c19d1fe6002c7910aa0bba92d0e5cae6e45f9e0b4d591db9b60bda6"
MANIFEST = "docs/examples/template-benchmark-reference.synthetic.json"
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
BRAND = "docs/examples/brand-registry.synthetic.json"


def check_worktree(root: Path, sha: str) -> None:
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(root), *args], text=True, timeout=30
        ).strip()

    if (
        not re.fullmatch(r"[0-9a-f]{40}", sha)
        or Path(git("rev-parse", "--show-toplevel")).resolve() != root.resolve()
        or git("rev-parse", "HEAD") != sha
    ):
        raise ValueError("worktree identity mismatch")
    if git("status", "--porcelain", "--untracked-files=all"):
        raise ValueError("dirty worktree")


def command(args, root, env, log, *, timeout=180):
    with log.open("xb") as stream:
        subprocess.run(
            args,
            cwd=root,
            env=env,
            stdout=stream,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=timeout,
        )


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def measure(root, sha, output, manifest, side, pair, env):
    from scripts.compare_template_benchmarks import _CASES, _json, _rows
    from scripts.verify_template_benchmark_reference import verify

    check_worktree(root, sha)
    if _sha(manifest) != PIN:
        raise ValueError("reference digest mismatch")
    expected = _json(manifest.read_text())["run_identity"][2:]
    digests = [f"{_sha(root / path)}  {path}" for path in ("uv.lock", FONT, BRAND)]
    python = [sys.executable, "-E", "-s", "-B"]
    versions = subprocess.check_output(
        python
        + [
            "-c",
            "import sys, cairosvg, PIL; print('Python', sys.version.split()[0]); "
            "print('CairoSVG', cairosvg.__version__, 'Pillow', PIL.__version__)",
        ],
        cwd=root,
        env=env,
        text=True,
        timeout=30,
    ).splitlines()
    if digests + versions != expected:
        raise ValueError("recorded runtime identity differs")
    env = env | {
        "POSTER_TEMPLATE_PREVIEW_FONT_FILE": FONT,
        "POSTER_TEMPLATE_PREVIEW_FONT_SHA256": digests[1].split()[0],
        "POSTER_TEMPLATE_PREVIEW_FONT_INDEX": "2",
        "POSTER_TEMPLATE_PREVIEW_FONT_WEIGHT": "700",
        "POSTER_DESIGN_BRAND_REGISTRY_FILE": BRAND,
    }
    output.mkdir()
    records = output / "records"
    records.mkdir()
    (records / "run_identity.txt").write_text(
        "\n".join([f"checked_out={sha}", f"source={sha}", *expected]) + "\n"
    )
    for name in ("regression", "challenge"):
        args = python + [
            "-m",
            "scripts.run_template_brand_benchmark",
            "--dataset",
            name,
            "--output-dir",
            str(records),
        ]
        if name == "challenge":
            args.append("--profile")
        command(args, root, env, output / f"{name}.log")
    check_worktree(root, sha)
    report = verify(manifest, PIN, records, sha, sha)
    (output / "verified_summary.json").write_text(json.dumps(report, indent=2) + "\n")
    cohorts = {}
    for name in ("regression", "challenge"):
        folder = records if name == "regression" else records / "challenge"
        raw = (folder / _CASES).read_text()
        _rows(raw)
        cohorts[name] = {
            row["case_id"]: float(row["candidate_latency_ms"])
            for row in csv.DictReader(io.StringIO(raw))
        }
    return {"round": pair, "side": side, "verified": True, "cohorts": cohorts}


def run_experiment(reference: Path, candidate: Path, candidate_sha: str, output: Path, rounds: int):
    order = schedule(rounds)
    reference, candidate, output = (path.resolve() for path in (reference, candidate, output))
    if reference == candidate or reference in candidate.parents or candidate in reference.parents:
        raise ValueError("distinct worktrees required")
    if any(output == root or root in output.parents for root in (reference, candidate)):
        raise ValueError("output must be outside worktrees")
    if candidate_sha == REFERENCE:
        raise ValueError("distinct source identities required")
    roots = {"reference": (reference, REFERENCE), "candidate": (candidate, candidate_sha)}
    for root, sha in roots.values():
        check_worktree(root, sha)
    output.mkdir()
    home = output / "home"
    home.mkdir()
    env = {
        "PATH": os.defpath,
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
    }
    # Keep this diagnostic outside measured subprocesses and before warmups.
    # A failed historical comparison still leaves the environment record behind.
    try:
        identity = subprocess.check_output(
            [sys.executable, "-E", "-s", "-B", "-m", "scripts.record_template_raster_identity"],
            cwd=candidate,
            env=env,
            timeout=45,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        identity = (json.dumps({"schema": 1, "error": type(exc).__name__}) + "\n").encode()
    (output / "raster_identity.json").write_bytes(identity)
    manifest = candidate / MANIFEST
    for side in ("reference", "candidate"):
        measure(*roots[side], output / f"warmup-{side}", manifest, side, -1, env)
    observations = [
        measure(*roots[side], output / f"round-{pair}-{side}", manifest, side, pair, env)
        for pair, sides in enumerate(order)
        for side in sides
    ]
    report = summarize(observations, rounds)
    report.update(
        {
            "execution_mode": "serial_local_subprocesses",
            "warmup": "host_caches_only",
            "reference_source": REFERENCE,
            "candidate_source": candidate_sha,
        }
    )
    temp = output / "controlled_summary.tmp"
    temp.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    temp.replace(output / "controlled_summary.json")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-worktree", type=Path, required=True)
    parser.add_argument("--candidate-worktree", type=Path, required=True)
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--rounds", type=int, choices=(2, 4, 6), default=4)
    args = parser.parse_args()
    try:
        run_experiment(
            args.reference_worktree,
            args.candidate_worktree,
            args.candidate_sha,
            args.output_dir,
            args.rounds,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"controlled benchmark rejected: {exc}\n")


if __name__ == "__main__":
    main()
