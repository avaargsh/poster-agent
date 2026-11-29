"""Offline archive and new-directory recovery for quiesced application data."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

MAX_FILES = 100_000
MAX_BYTES = 20 * 1024**3


class BackupError(ValueError):
    """The backup or recovery cannot be safely completed."""


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def create_backup(source: Path, archive: Path) -> dict:
    """Archive a stopped application's directory; never overwrite an archive."""
    if source.is_symlink() or not source.is_dir():
        raise BackupError("source must be an existing real directory")
    source = source.resolve()
    archive = archive.absolute()
    if archive.exists() or archive.is_symlink() or archive.resolve().is_relative_to(source):
        raise BackupError("archive must be a new file outside the source directory")
    count = 0
    total = 0
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=archive.parent, delete=False) as output:
            temporary = Path(output.name)
            with tarfile.open(fileobj=output, mode="w:gz", dereference=True) as tar:
                for path in sorted(source.rglob("*")):
                    if path.is_symlink() or not (path.is_dir() or path.is_file()):
                        raise BackupError("source contains unsupported filesystem objects")
                    count += 1
                    if path.is_file():
                        total += path.stat().st_size
                    if count > MAX_FILES or total > MAX_BYTES:
                        raise BackupError("source exceeds backup limits")
                    tar.add(path, arcname=path.relative_to(source).as_posix(), recursive=False)
            output.flush()
            os.fsync(output.fileno())
        digest = _sha256(temporary)
        os.link(temporary, archive)
        return {"status": "BACKUP_CREATED", "entries": count, "bytes": total, "sha256": digest}
    except (OSError, tarfile.TarError) as exc:
        raise BackupError("backup failed") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def restore_backup(
    archive: Path, destination: Path, *, expected_sha256: str | None = None
) -> dict:
    """Restore regular files into a NEW directory, never into live application data."""
    if destination.exists() or destination.is_symlink():
        raise BackupError("restore destination must not exist")
    created = False
    count = 0
    total = 0
    names = set()
    try:
        digest = _sha256(archive)
        if expected_sha256 is not None and digest != expected_sha256:
            raise BackupError("archive SHA-256 mismatch")
        destination.mkdir(mode=0o700)
        created = True
        with tarfile.open(archive, mode="r|gz") as tar:
            for member in tar:
                relative = PurePosixPath(member.name)
                if (
                    relative.is_absolute()
                    or not relative.parts
                    or ".." in relative.parts
                    or relative.as_posix() in names
                    or not (member.isdir() or member.isreg())
                    or member.size < 0
                ):
                    raise BackupError("unsupported archive member")
                names.add(relative.as_posix())
                count += 1
                total += member.size
                if count > MAX_FILES or total > MAX_BYTES:
                    raise BackupError("archive exceeds restore limits")
                target = destination.joinpath(*relative.parts)
                if member.isdir():
                    target.mkdir(mode=0o700, parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    stream = tar.extractfile(member)
                    if stream is None:
                        raise BackupError("archive member cannot be read")
                    with stream, target.open("xb") as output:
                        os.chmod(target, 0o600)
                        shutil.copyfileobj(stream, output, length=1024 * 1024)
                    if target.stat().st_size != member.size:
                        raise BackupError("archive member size mismatch")
        return {
            "status": "RESTORED_TO_NEW_DIRECTORY",
            "entries": count,
            "bytes": total,
            "sha256": digest,
        }
    except (OSError, EOFError, tarfile.TarError, BackupError) as exc:
        if created:
            shutil.rmtree(destination)
        if isinstance(exc, BackupError):
            raise
        raise BackupError("restore failed; destination was not accepted") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup = subparsers.add_parser("backup")
    backup.add_argument("source", type=Path)
    backup.add_argument("archive", type=Path)
    backup.add_argument("--stopped", action="store_true", help="confirm all data writers stopped")
    restore = subparsers.add_parser("restore")
    restore.add_argument("archive", type=Path)
    restore.add_argument("destination", type=Path)
    restore.add_argument("--sha256", help="expected SHA-256 from a trusted backup receipt")
    args = parser.parse_args()
    try:
        if args.command == "backup":
            if not args.stopped:
                raise BackupError("stop all writers before backup; --stopped is required")
            result = create_backup(args.source, args.archive)
        else:
            result = restore_backup(args.archive, args.destination, expected_sha256=args.sha256)
        print(json.dumps(result))
        return 0
    except BackupError as exc:
        print(json.dumps({"status": "FAILED", "reason": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
