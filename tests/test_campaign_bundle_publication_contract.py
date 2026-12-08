"""Exercise reuse of the existing exclusive M6 publisher for a draft bundle.

This is local storage coverage, not a Campaign execution or publish endpoint.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import signal
import subprocess
import sys
from zipfile import ZipFile

import pytest
from PIL import Image

_WORKER = r"""
import os
import signal
import sys
from contextlib import contextmanager
from pathlib import Path
from scripts import validate_m6_cohort as publisher

if sys.argv[3] == "crash":
    real_file = publisher.tempfile.NamedTemporaryFile

    class KillDuringWrite:
        def __init__(self, handle):
            self.handle = handle
            self.name = handle.name

        def write(self, payload):
            self.handle.write(payload[:len(payload) // 2])
            self.handle.flush()
            os.fsync(self.handle.fileno())
            os.kill(os.getpid(), signal.SIGKILL)

    @contextmanager
    def crash_file(*args, **kwargs):
        with real_file(*args, **kwargs) as handle:
            yield KillDuringWrite(handle)

    publisher.tempfile.NamedTemporaryFile = crash_file

try:
    publisher._publish_report(Path(sys.argv[1]), Path(sys.argv[2]).read_bytes())
except publisher.M6ValidationError:
    raise SystemExit(2)
"""


def _bundle(color):
    png = io.BytesIO()
    Image.new("RGB", (16, 16), color).save(png, format="PNG")
    draft = png.getvalue()
    archive = io.BytesIO()
    with ZipFile(archive, mode="w") as out:
        out.writestr("scene.png", draft)
        out.writestr(
            "receipt.json",
            json.dumps({"png_sha256": hashlib.sha256(draft).hexdigest(), "release_ready": False}),
        )
    return archive.getvalue()


@pytest.mark.skipif(os.name != "posix", reason="tests SIGKILL and local hard-link semantics")
def test_crash_and_competing_campaign_bundle_writers_never_expose_partial(tmp_path):
    created = tmp_path / "attempt.zip"
    first = tmp_path / "worker-one.zip"
    second = tmp_path / "worker-two.zip"
    first.write_bytes(_bundle("navy"))
    second.write_bytes(_bundle("silver"))

    def command(payload, flag="normal"):
        return [sys.executable, "-c", _WORKER, str(created), str(payload), flag]

    crashed = subprocess.run(command(first, "crash"), capture_output=True, timeout=20)
    assert crashed.returncode == -signal.SIGKILL
    assert not created.exists()
    [unpublished] = list(tmp_path.glob(".m6-report-*.tmp"))
    assert unpublished.read_bytes() == first.read_bytes()[: first.stat().st_size // 2]

    writers = [
        subprocess.Popen(command(payload), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for payload in (first, second)
    ]
    try:
        for writer in writers:
            writer.communicate(timeout=20)
    finally:
        for writer in writers:
            if writer.poll() is None:
                writer.kill()
                writer.wait()
    assert sorted(writer.returncode for writer in writers) == [0, 2]
    assert created.read_bytes() in (first.read_bytes(), second.read_bytes())
    with ZipFile(created) as actual:
        assert actual.testzip() is None
        image = actual.read("scene.png")
        receipt = json.loads(actual.read("receipt.json"))
        assert receipt == {
            "png_sha256": hashlib.sha256(image).hexdigest(),
            "release_ready": False,
        }
    prior_bytes = created.read_bytes()
    replay = subprocess.run(command(second), capture_output=True, timeout=20)
    assert replay.returncode == 2 and created.read_bytes() == prior_bytes
