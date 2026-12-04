"""Exercise the deployment notice gate without needing a wheel in unit tests."""

import hashlib
from importlib.metadata import Distribution

import pytest

from scripts import verify_fonttools_notices as notices


@pytest.fixture
def installed(tmp_path, monkeypatch):
    folder = tmp_path / "fonttools-4.69.1.dist-info"
    license_dir = folder / "licenses"
    license_dir.mkdir(parents=True)
    (folder / "METADATA").write_text(
        "Name: fonttools\nVersion: 4.69.1\nLicense-File: LICENSE\nLicense-File: LICENSE.external\n"
    )
    hashes = {}
    rows = []
    for name in ["LICENSE", "LICENSE.external"]:
        data = ("fixture " + name).encode()
        path = license_dir / name
        path.write_bytes(data)
        hashes[name] = hashlib.sha256(data).hexdigest()
        rows.append(f"{path.relative_to(tmp_path).as_posix()},,\n")
    (folder / "RECORD").write_text("".join(rows))
    monkeypatch.setattr(notices, "NOTICE_SHA256", hashes)
    return folder, license_dir, hashes


def test_verified_receipt(installed):
    folder, _, hashes = installed
    assert notices.verify(Distribution.at(folder)) == {"version": "4.69.1", "notices": hashes}


@pytest.mark.parametrize(
    "tamper", ["missing-content", "changed-bytes", "unlisted", "missing-metadata", "wrong-version"]
)
def test_bad_notice_rejected(installed, tamper):
    folder, licenses, _ = installed
    path = licenses / "LICENSE.external"
    if tamper == "missing-content":
        path.unlink()
    elif tamper == "changed-bytes":
        path.write_bytes(b"changed")
    elif tamper == "unlisted":
        first_line = (folder / "RECORD").read_text().splitlines()[0]
        (folder / "RECORD").write_text(first_line + "\n")
    elif tamper == "missing-metadata":
        (folder / "METADATA").write_text("Name: fonttools\nVersion: 4.69.1\n")
    else:
        p = folder / "METADATA"
        p.write_text(p.read_text().replace("4.69.1", "4.69.2"))
    with pytest.raises(notices.NoticeError):
        notices.verify(Distribution.at(folder))
