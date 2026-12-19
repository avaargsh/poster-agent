"""Contracts for explicit CI lanes and the revisions they validate."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SOURCE_HEAD = "${{ github.event.pull_request.head.sha }}"


def workflow(name):
    # Preserve GitHub's `on` key as text instead of YAML 1.1's boolean True.
    return yaml.load((ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader)


def test_skipped_label_jobs_cannot_cancel_other_validation_lanes():
    ci = workflow("ci.yml")
    compat = workflow("langgraph-compat.yml")
    assert "concurrency" not in ci
    assert "concurrency" not in compat
    groups = []
    for job in [*ci["jobs"].values(), *compat["jobs"].values()]:
        policy = job["concurrency"]
        assert policy["cancel-in-progress"] == "true"
        groups.append(policy["group"])
    assert len(set(groups)) == len(groups)


def test_browser_and_compatibility_labels_check_out_the_declared_source_head():
    for filename, job in [("ci.yml", "browser-smoke"), ("langgraph-compat.yml", "migration")]:
        steps = workflow(filename)["jobs"][job]["steps"]
        checkout = next(
            step for step in steps if step.get("uses", "").startswith("actions/checkout@")
        )
        assert checkout.get("with", {}).get("ref") == SOURCE_HEAD


def test_frontend_changes_receive_merge_and_source_build_checks():
    ci = workflow("ci.yml")
    assert "frontend/**" in ci["on"]["pull_request"]["paths"]
    assert set(ci["on"]) == {"workflow_dispatch", "pull_request"}
    assert set(ci["on"]["pull_request"]["types"]) == {"ready_for_review", "labeled"}
    steps = ci["jobs"]["frontend-check"]["steps"]
    checkout_positions = [
        index
        for index, step in enumerate(steps)
        if step.get("uses", "").startswith("actions/checkout@")
    ]
    assert len(checkout_positions) == 2
    first, second = checkout_positions
    assert "ref" not in steps[first].get("with", {})
    assert steps[second]["with"]["ref"] == SOURCE_HEAD
    for start, end, verifier, sha in [
        (first, second, "verify_merge", "${{ github.sha }}"),
        (second, len(steps), "verify_head", SOURCE_HEAD),
    ]:
        lane = steps[start:end]
        commands = "\n".join(step.get("run", "") for step in lane)
        assert commands.index("npm ci") < commands.index("npm run test:canvas")
        assert commands.index("npm run test:canvas") < commands.index("npm run build")
        check = next(step for step in lane if step.get("id") == verifier)
        assert "git diff --exit-code" in check["run"]
        assert "git ls-files --others --exclude-standard" in check["run"]
        for path in (
            "../app/templates/index.html",
            "../app/static/workbench",
            "../app/templates/canvas.html",
            "../app/static/canvas",
        ):
            assert check["run"].count(path) == 2
        upload = next(
            step for step in lane if step.get("uses", "").startswith("actions/upload-artifact@")
        )
        assert lane.index(check) < lane.index(upload)
        assert upload["if"] == "${{ failure() && steps." + verifier + ".outcome == 'failure' }}"
        assert sha in upload["with"]["name"]
        assert upload["with"]["include-hidden-files"] == "true"
        assert upload["with"]["retention-days"] == "1"
        assert upload["with"]["if-no-files-found"] == "error"
        assert not check.get("continue-on-error")
        assert not upload.get("continue-on-error")


def test_python_quick_ci_budgets_for_both_locked_suites():
    job = workflow("ci.yml")["jobs"]["python-tests"]
    test_steps = [step for step in job["steps"] if "python -m pytest -q" in step.get("run", "")]
    assert len(test_steps) == 2
    assert test_steps[1]["if"] == "${{ github.event_name == 'pull_request' }}"
    assert int(job["timeout-minutes"]) >= 30
    assert "continue-on-error" not in job
    assert not any(step.get("continue-on-error") for step in test_steps)


@pytest.mark.parametrize("has_mcp", [False, True])
def test_locked_install_supports_source_heads_before_the_mcp_extra(tmp_path, has_mcp):
    if not shutil.which("bash"):
        pytest.skip("CI installer uses bash")
    project = '[project]\nname="ci-fixture"\nversion="0.0.0"\n'
    if has_mcp:
        project += "[project.optional-dependencies]\nmcp=[]\n"
    (tmp_path / "pyproject.toml").write_text(project)
    binary = tmp_path / "uv"
    binary.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$UV_TEST_LOG"\n')
    binary.chmod(0o700)
    (tmp_path / "python3").symlink_to(sys.executable)
    steps = workflow("ci.yml")["jobs"]["python-tests"]["steps"]
    script = next(
        step["run"]
        for step in steps
        if step["name"] == "Verify lock and install base + dev environment"
    )
    log = tmp_path / "uv.log"
    subprocess.run(
        ["bash", "-e", "-c", script],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
            "UV_TEST_LOG": str(log),
        },
        check=True,
    )
    assert log.read_text().splitlines() == [
        "lock --check",
        "sync --locked" + (" --extra mcp" if has_mcp else ""),
    ]


def test_controlled_benchmark_is_independent_and_pins_both_worktrees():
    ci = workflow("ci.yml")
    assert ci["permissions"] == {"contents": "read"}
    job = ci["jobs"]["controlled-template-benchmark"]
    assert " ".join(job["if"].split()) == (
        "${{ github.event_name == 'pull_request' && "
        "github.event.action == 'labeled' && "
        "github.event.label.name == 'ci:controlled-benchmark' && "
        "github.event.pull_request.head.repo.full_name == github.repository }}"
    )
    reference = "d1893d94cb8cabe69a95ebe6f4410f52345f17fa"
    assert job["env"]["SOURCE_HEAD"] == SOURCE_HEAD
    assert job["env"]["REFERENCE_HEAD"] == reference
    assert job["defaults"]["run"]["working-directory"] == "candidate"
    assert "runner.temp" not in str(job["env"])
    steps = job["steps"]
    checkouts = [
        step["with"] for step in steps if step.get("uses", "").startswith("actions/checkout@")
    ]
    assert checkouts == [
        {"ref": SOURCE_HEAD, "path": "candidate", "persist-credentials": "false"},
        {"ref": reference, "path": "reference", "persist-credentials": "false"},
    ]
    measure = next(step for step in steps if "execute alternating" in step["name"])
    assert measure["env"]["EVIDENCE_DIR"] == "${{ runner.temp }}/controlled-template-benchmark"
    commands = "\n".join(step.get("run", "") for step in steps)
    assert "cmp uv.lock ../reference/uv.lock" in commands
    assert "cmp pyproject.toml ../reference/pyproject.toml" in commands
    assert "--no-install-project" in commands
    assert (
        "uv --offline run --no-sync python -m scripts.run_controlled_template_benchmark" in commands
    )
    for argument in (
        '--reference-worktree "$GITHUB_WORKSPACE/reference"',
        '--candidate-worktree "$GITHUB_WORKSPACE/candidate"',
        '--candidate-sha "$SOURCE_HEAD"',
        "--rounds 2",
        'test -s "$EVIDENCE_DIR/experiment/controlled_summary.json"',
    ):
        assert argument in commands
    assert "continue-on-error" not in job
    assert not any(step.get("continue-on-error") for step in steps)
    upload = steps[-1]
    assert upload["if"] == "${{ always() }}"
    assert upload["with"]["name"] == (
        "controlled-template-benchmark-${{ github.run_id }}-${{ github.run_attempt }}"
    )
    prefix = "${{ runner.temp }}/controlled-template-benchmark/"
    assert upload["with"]["path"].splitlines() == [
        prefix + "host_identity.txt",
        prefix + "experiment/raster_identity.json",
        prefix + "experiment/*/*.log",
        prefix + "experiment/*/records/",
        prefix + "experiment/*/verified_summary.json",
        prefix + "experiment/controlled_summary.json",
    ]


def test_pixel_probe_is_separate_from_timing_and_historical_gate():
    job = workflow("ci.yml")["jobs"]["controlled-template-benchmark"]
    steps = job["steps"]
    timing = next(step for step in steps if "execute alternating" in step["name"])
    probe = next(step for step in steps if "decoded pixels" in step["name"])
    upload = next(step for step in steps if "RGBA digests" in step["name"])
    assert steps.index(timing) < steps.index(probe) < steps.index(upload)
    assert probe["if"] == "${{ !cancelled() && steps.controlled_environment.outcome == 'success' }}"
    assert 'cd "$GITHUB_WORKSPACE/reference"' in probe["run"]
    assert "candidate/scripts/probe_template_raster_pixels.py" in probe["run"]
    assert upload["with"]["path"].endswith("/template-raster-pixel-probe/probe.json")
    assert "raster-pixel-probe" not in steps[-1]["with"]["path"]


def test_ci_checkout_steps_do_not_persist_repository_credentials():
    ci = workflow("ci.yml")
    assert ci["permissions"] == {"contents": "read"}
    for job_name, job in ci["jobs"].items():
        for step in job["steps"]:
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step.get("with", {}).get("persist-credentials") == "false", job_name


def test_external_workflow_actions_use_full_commit_shas():
    import re

    for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
        for job in workflow(path.name)["jobs"].values():
            for step in job.get("steps", []):
                action = step.get("uses", "")
                if action and not action.startswith(("./", "docker://")):
                    assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", action), (path.name, action)


def test_real_ocr_checkout_is_read_only_and_manual_only():
    ci = workflow("real-ocr.yml")
    assert set(ci["on"]) == {"workflow_dispatch"}
    assert ci["permissions"] == {"contents": "read"}
    steps = ci["jobs"]["real-ocr"]["steps"]
    checkouts = [step for step in steps if step.get("uses", "").startswith("actions/checkout@")]
    assert len(checkouts) == 1
    assert checkouts[0]["with"]["persist-credentials"] == "false"


def test_repository_checkouts_never_persist_credentials():
    """Checkout access is transient in every CI lane, including manual jobs."""
    checkout_locations = []
    violations = []
    workflow_dir = ROOT / ".github/workflows"
    for path in sorted(workflow_dir.iterdir()):
        if path.suffix not in {".yaml", ".yml"}:
            continue
        for job_name, job in workflow(path.name)["jobs"].items():
            for index, step in enumerate(job.get("steps", []), start=1):
                action = step.get("uses", "").casefold()
                if not action.startswith("actions/checkout@"):
                    continue
                location = f"{path.name}:{job_name}:{step.get('name') or index}"
                checkout_locations.append(location)
                if (step.get("with") or {}).get("persist-credentials") != "false":
                    violations.append(location)
    assert checkout_locations, "No checkout actions were checked"
    assert not violations, "Checkouts must set persist-credentials: false: " + ", ".join(violations)
