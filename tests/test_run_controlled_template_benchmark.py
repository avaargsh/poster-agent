import subprocess
import sys

import pytest

from scripts import run_controlled_template_benchmark as driver


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def test_worktree_pin_and_cleanliness(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "tracked").write_text("original")
    git(tmp_path, "add", "tracked")
    git(
        tmp_path,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "initial",
    )
    sha = git(tmp_path, "rev-parse", "HEAD")
    driver.check_worktree(tmp_path, sha)
    with pytest.raises(ValueError, match="identity"):
        driver.check_worktree(tmp_path, "0" * 40)
    (tmp_path / "tracked").write_text("changed")
    with pytest.raises(ValueError, match="dirty"):
        driver.check_worktree(tmp_path, sha)


def test_command_failure_retains_log(tmp_path):
    log = tmp_path / "run.log"
    with pytest.raises(subprocess.CalledProcessError):
        driver.command(
            [sys.executable, "-c", "print('diagnostic'); raise SystemExit(3)"], tmp_path, {}, log
        )
    assert log.read_text().strip() == "diagnostic"


def test_command_timeout(tmp_path):
    with pytest.raises(subprocess.TimeoutExpired):
        driver.command(
            [sys.executable, "-c", "import time; time.sleep(3)"],
            tmp_path,
            {},
            tmp_path / "log",
            timeout=0.1,
        )


@pytest.fixture
def worktrees(tmp_path, monkeypatch):
    ref, candidate = tmp_path / "ref", tmp_path / "candidate"
    ref.mkdir()
    candidate.mkdir()
    monkeypatch.setattr(driver, "check_worktree", lambda *args: None)
    monkeypatch.setattr(driver.subprocess, "check_output", lambda *a, **kw: b'{"schema": 1}')
    return ref, candidate


def test_balanced_execution_and_warmup(tmp_path, worktrees, monkeypatch):
    calls = []

    def measure(root, sha, output, manifest, side, pair, env):
        calls.append((side, pair, output.name))
        output.mkdir()
        return {
            "round": pair,
            "side": side,
            "verified": True,
            "cohorts": {
                name: {str(i): 10.0 for i in range(60)} for name in ("regression", "challenge")
            },
        }

    monkeypatch.setattr(driver, "measure", measure)
    output = tmp_path / "result"
    report = driver.run_experiment(*worktrees, "a" * 40, output, 2)
    assert [(side, pair) for side, pair, _ in calls] == [
        ("reference", -1),
        ("candidate", -1),
        ("reference", 0),
        ("candidate", 0),
        ("candidate", 1),
        ("reference", 1),
    ]
    assert report["cohorts"]["regression"]["paired_count"] == 120
    assert report["common_host_verified"] is False
    assert (output / "controlled_summary.json").is_file()


def test_failure_does_not_publish(tmp_path, worktrees, monkeypatch):
    def fail(*args):
        raise ValueError("reference drift")

    monkeypatch.setattr(driver, "measure", fail)
    output = tmp_path / "result"
    with pytest.raises(ValueError, match="reference drift"):
        driver.run_experiment(*worktrees, "a" * 40, output, 2)
    assert output.is_dir()
    assert (output / "raster_identity.json").read_text() == '{"schema": 1}'
    assert not (output / "controlled_summary.json").exists()


def test_output_inside_worktree_rejected(worktrees):
    with pytest.raises(ValueError, match="outside"):
        driver.run_experiment(*worktrees, "a" * 40, worktrees[1] / "output", 2)
