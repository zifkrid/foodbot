import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
import stat
import tarfile
import tempfile
from uuid import uuid4

from app.services.backup_service import (
    BackupVerificationError,
    create_verified_backup,
)
from app.utils.process_lock import ProcessLock, ProcessLockError
from scripts.restore_drill import RestoreDrillError, _verify_restored_database


class RollbackStorageError(RuntimeError):
    """Raised when a filesystem-sensitive rollback operation is unsafe."""


@dataclass(frozen=True)
class UploadArchiveResult:
    archive_name: str
    members: int

    def to_payload(self) -> dict[str, str | int]:
        return {
            "status": "ok",
            "operation": "uploads_archive",
            "archive": self.archive_name,
            "members": self.members,
        }


@dataclass(frozen=True)
class DatabaseReplacementResult:
    live_database_name: str
    preserved_backup_name: str
    integrity_check: str
    foreign_key_violations: int
    alembic_revision: str

    def to_payload(self) -> dict[str, str | int]:
        return {
            "status": "ok",
            "operation": "database_replace",
            "live_database": self.live_database_name,
            "preserved_backup": self.preserved_backup_name,
            "integrity_check": self.integrity_check,
            "foreign_key_violations": self.foreign_key_violations,
            "sentinel": "present",
            "alembic_revision": self.alembic_revision,
        }


def _checked_archive_member(member: tarfile.TarInfo) -> tarfile.TarInfo:
    member_path = PurePosixPath(member.name)
    if member_path.is_absolute() or ".." in member_path.parts:
        raise RollbackStorageError("unsafe upload archive path")
    if member.issym() or member.islnk():
        raise RollbackStorageError("upload archive contains a link")
    return member


def create_upload_archive(uploads: Path, destination: Path) -> UploadArchiveResult:
    """Create, verify, and atomically publish an archive inside the backup mount."""
    source = Path(uploads).resolve()
    archive_path = Path(destination).resolve()
    try:
        source_stat = os.stat(source)
    except OSError as exc:
        raise RollbackStorageError("uploads directory is not accessible") from exc
    if not stat.S_ISDIR(source_stat.st_mode):
        raise RollbackStorageError("uploads source is not a directory")
    if archive_path.exists():
        raise RollbackStorageError("uploads archive already exists")

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{archive_path.name}.",
        suffix=".tmp",
        dir=archive_path.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with tarfile.open(temporary, mode="w:gz") as archive:
            archive.add(
                source,
                arcname="uploads",
                recursive=True,
                filter=_checked_archive_member,
            )
        with tarfile.open(temporary, mode="r:gz") as archive:
            members = archive.getmembers()
            for member in members:
                _checked_archive_member(member)
                if member.isfile():
                    extracted = archive.extractfile(member)
                    if extracted is None:
                        raise RollbackStorageError("upload archive member is unreadable")
                    with extracted:
                        while extracted.read(1024 * 1024):
                            pass
        os.replace(temporary, archive_path)
    except RollbackStorageError:
        raise
    except (OSError, tarfile.TarError) as exc:
        raise RollbackStorageError("uploads archive could not be created") from exc
    finally:
        temporary.unlink(missing_ok=True)
    return UploadArchiveResult(archive_name=archive_path.name, members=len(members))


def _inspect_sqlite_sidecars(live_database: Path) -> None:
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{live_database}{suffix}")
        try:
            os.stat(sidecar)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise RollbackStorageError("sqlite sidecar inspection failed") from exc
        raise RollbackStorageError("sqlite sidecar present")


def _database_identity(path: Path) -> tuple[int, int, int, int]:
    try:
        metadata = os.stat(path)
    except OSError as exc:
        raise RollbackStorageError("live database is not accessible") from exc
    if not stat.S_ISREG(metadata.st_mode):
        raise RollbackStorageError("live database is not a regular file")
    return (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns)


def replace_live_database(
    live_database: Path,
    source_backup: Path,
    preserved_backup: Path,
    *,
    expected_revision: str,
    sentinel_title: str,
    lock_path: Path | None = None,
) -> DatabaseReplacementResult:
    """Verify, preserve, and atomically replace a stopped bot's SQLite database."""
    live = Path(live_database).resolve()
    source = Path(source_backup).resolve()
    preserved = Path(preserved_backup).resolve()
    if len({live, source, preserved}) != 3:
        raise RollbackStorageError("database paths must be distinct")

    lock = ProcessLock(Path(lock_path).resolve() if lock_path else live.parent / "bot.lock")
    lock.acquire()
    candidate = live.parent / f".{live.name}.restore.{uuid4().hex}.tmp"
    try:
        original_identity = _database_identity(live)
        _inspect_sqlite_sidecars(live)
        create_verified_backup(live, preserved)
        create_verified_backup(source, candidate)
        integrity, violations, revision = _verify_restored_database(
            candidate,
            expected_revision=expected_revision,
            sentinel_title=sentinel_title,
        )
        if _database_identity(live) != original_identity:
            raise RollbackStorageError("live database changed during replacement")
        _inspect_sqlite_sidecars(live)
        if os.stat(candidate).st_dev != os.stat(live.parent).st_dev:
            raise RollbackStorageError("restore candidate is not on the live filesystem")
        os.replace(candidate, live)
        _verify_restored_database(
            live,
            expected_revision=expected_revision,
            sentinel_title=sentinel_title,
        )
    finally:
        candidate.unlink(missing_ok=True)
        lock.release()

    return DatabaseReplacementResult(
        live_database_name=live.name,
        preserved_backup_name=preserved.name,
        integrity_check=integrity,
        foreign_key_violations=violations,
        alembic_revision=revision,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run UID-scoped upload/archive and SQLite rollback operations."
    )
    subparsers = parser.add_subparsers(dest="operation", required=True)
    archive_parser = subparsers.add_parser("archive-uploads")
    archive_parser.add_argument("--uploads", type=Path, required=True)
    archive_parser.add_argument("--destination", type=Path, required=True)
    replace_parser = subparsers.add_parser("replace-database")
    replace_parser.add_argument("--live-database", type=Path, required=True)
    replace_parser.add_argument("--source-backup", type=Path, required=True)
    replace_parser.add_argument("--preserved-backup", type=Path, required=True)
    replace_parser.add_argument("--expected-revision", required=True)
    replace_parser.add_argument("--sentinel-title", required=True)
    args = parser.parse_args()
    result: UploadArchiveResult | DatabaseReplacementResult
    try:
        if args.operation == "archive-uploads":
            result = create_upload_archive(args.uploads, args.destination)
        else:
            result = replace_live_database(
                args.live_database,
                args.source_backup,
                args.preserved_backup,
                expected_revision=args.expected_revision,
                sentinel_title=args.sentinel_title,
            )
    except (
        BackupVerificationError,
        OSError,
        ProcessLockError,
        RestoreDrillError,
        RollbackStorageError,
        ValueError,
    ):
        print('{"reason":"rollback_storage_failed","status":"error"}')
        return 1
    print(json.dumps(result.to_payload(), separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
