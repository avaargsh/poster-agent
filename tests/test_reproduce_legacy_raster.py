import hashlib

import pytest

from scripts import reproduce_legacy_raster as replay


def test_private_fontconfig_changes_only_the_subpixel_rule(tmp_path, monkeypatch):
    system = tmp_path / "system"
    conf = system / "conf.d"
    conf.mkdir(parents=True)
    (system / "fonts.conf").write_text("base config")
    (conf / "10-sub-pixel-none.conf").write_text("none")
    (conf / "10-hinting-slight.conf").write_text("unmodified")
    source = tmp_path / "ubuntu-rgb.conf"
    source.write_bytes(b"rgb fixture")
    monkeypatch.setattr(replay, "RGB_RULE_SHA", hashlib.sha256(source.read_bytes()).hexdigest())
    result = replay.private_fontconfig(system, tmp_path / "isolated", source)
    assert result.read_text() == "base config"
    rules = result.parent / "conf.d"
    assert sorted(p.name for p in rules.iterdir()) == ["10-hinting-slight.conf", replay.RGB_RULE]
    assert (rules / replay.RGB_RULE).read_bytes() == b"rgb fixture"
    assert (rules / "10-hinting-slight.conf").read_text() == "unmodified"
    assert (conf / "10-sub-pixel-none.conf").read_text() == "none"


def test_wrong_freetype_bytes_fail_before_render(tmp_path, monkeypatch):
    input_file = tmp_path / "freetype.so"
    input_file.write_bytes(b"unexpected binary")
    dest = tmp_path / "artifacts"
    monkeypatch.setattr(replay, "check_worktree", lambda *args: None)
    with pytest.raises(ValueError, match="invalid pinned input"):
        replay.reproduce(tmp_path / "reference", input_file, input_file, dest)
    assert not dest.exists()


def test_refuses_output_inside_historical_checkout(tmp_path):
    with pytest.raises(ValueError, match="outside both checkouts"):
        replay.reproduce(tmp_path, tmp_path / "lib", tmp_path / "rgb", tmp_path / "output")


def test_failed_reference_verification_keeps_logs_but_not_success_report(tmp_path, monkeypatch):
    reference = tmp_path / "reference"
    reference.mkdir()
    binary = tmp_path / "freetype"
    binary.write_bytes(b"test FreeType")
    output = tmp_path / "isolated-run"
    calls = []

    def command(args, root, env, log):
        assert root == reference
        assert set(env).isdisjoint({"LD_PRELOAD", "PYTHONPATH"})
        assert env["FONTCONFIG_FILE"].startswith(str(output))
        calls.append(args)
        log.write_text("attempted")

    def reject(manifest, pin, records, source, checkout):
        assert pin == replay.PIN and source == checkout == replay.REFERENCE
        assert (records / "run_identity.txt").is_file()
        raise ValueError("historical verification failed")

    monkeypatch.setattr(replay.sys, "platform", "linux")
    monkeypatch.setattr(replay, "check_worktree", lambda *args: None)
    monkeypatch.setattr(replay, "require_pin", lambda *args: None)
    monkeypatch.setattr(replay, "runtime_identity", lambda *args: ["uv-lock", "font-digest  font"])
    monkeypatch.setattr(
        replay, "private_fontconfig", lambda system, dest, rule: dest / "fonts.conf"
    )
    monkeypatch.setattr(replay, "command", command)
    monkeypatch.setattr(replay, "verify", reject)

    with pytest.raises(ValueError, match="historical verification failed"):
        replay.reproduce(reference, binary, binary, output)
    assert len(calls) == 2 and "--profile" not in calls[0] and "--profile" in calls[1]
    assert (output / "regression.log").read_text() == "attempted"
    assert not (output / "verified_summary.json").exists()
