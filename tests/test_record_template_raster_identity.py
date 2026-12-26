from hashlib import sha256
from subprocess import CompletedProcess

from scripts import record_template_raster_identity as probe


def test_font_match_records_file_identity_and_does_not_hide_fallback(tmp_path, monkeypatch):
    file = tmp_path / "fixture.ttc"
    file.write_bytes(b"fixture font")
    args_seen = []

    def run(args, **kwargs):
        args_seen.append(args)
        return CompletedProcess(args, 0, f"Different Font\nRegular\n2\n{file}\n", "warning")

    monkeypatch.setattr(probe.subprocess, "run", run)
    info = probe.font_match("Bold")
    assert args_seen[0][-1] == "Noto Sans CJK SC:style=Bold"
    assert info["file_sha256"] == sha256(b"fixture font").hexdigest()
    assert info["file_name"] == "fixture.ttc"
    assert info["face_index"] == 2
    assert not info["exact_family_and_style"]
    assert info["fontconfig_diagnostic_present"]


def test_mapped_libraries_deduplicate_and_exclude_unrelated_files(tmp_path):
    library = tmp_path / "libcairo.so.2.11804.4"
    library.write_bytes(b"fixture binary")
    line = f"abc-def r--p 0000 01:02 1 {library}"
    decoy = line.replace("libcairo.so", "libcairo-helper.so")
    assert probe.mapped_libraries([line, line, decoy, "abc-def r--p 0000 00:00 0"]) == {
        library.name: {"kind": "libcairo.so", "sha256": sha256(b"fixture binary").hexdigest()},
    }
