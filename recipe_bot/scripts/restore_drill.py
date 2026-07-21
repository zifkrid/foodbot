import argparse
from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import tempfile
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.services.backup_service import create_verified_backup


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class RestoreDrillError(RuntimeError):
    """Raised when a disposable restored database fails an acceptance check."""


@dataclass(frozen=True)
class RestoreDrillResult:
    backup_name: str
    integrity_check: str
    foreign_key_violations: int
    alembic_revision: str

    def to_payload(self) -> dict[str, str | int]:
        return {
            "status": "ok",
            "backup": self.backup_name,
            "integrity_check": self.integrity_check,
            "foreign_key_violations": self.foreign_key_violations,
            "sentinel": "present",
            "alembic_revision": self.alembic_revision,
        }


def _read_only_uri(path: Path) -> str:
    return f"{path.resolve().as_uri()}?mode=ro"


def _restore_disposable_copy(backup: Path, destination: Path) -> None:
    if not backup.is_file():
        raise RestoreDrillError("backup is missing")
    try:
        with closing(
            sqlite3.connect(_read_only_uri(backup), uri=True, timeout=10)
        ) as source:
            with closing(sqlite3.connect(destination, timeout=10)) as restored:
                source.backup(restored, pages=256, sleep=0.05)
    except sqlite3.Error as exc:
        raise RestoreDrillError("backup could not be restored") from exc


def _verify_restored_database(
    restored: Path,
    *,
    expected_revision: str,
    sentinel_title: str,
) -> tuple[str, int, str]:
    try:
        with closing(
            sqlite3.connect(_read_only_uri(restored), uri=True, timeout=10)
        ) as connection:
            integrity_row = connection.execute("PRAGMA integrity_check").fetchone()
            integrity = str(integrity_row[0]) if integrity_row else "missing result"
            if integrity != "ok":
                raise RestoreDrillError("integrity_check failed")

            violations = len(connection.execute("PRAGMA foreign_key_check").fetchall())
            if violations:
                raise RestoreDrillError("foreign_key_check failed")

            revision_row = connection.execute(
                "SELECT version_num FROM alembic_version"
            ).fetchone()
            revision = str(revision_row[0]) if revision_row else ""
            if revision != expected_revision:
                raise RestoreDrillError("alembic revision does not match")

            sentinel_row = connection.execute(
                "SELECT 1 FROM families WHERE title = ? LIMIT 1",
                (sentinel_title,),
            ).fetchone()
            if sentinel_row is None:
                raise RestoreDrillError("application sentinel is missing")
    except RestoreDrillError:
        raise
    except sqlite3.Error as exc:
        raise RestoreDrillError("restored database could not be verified") from exc
    return integrity, violations, revision


def run_restore_drill(
    backup: Path,
    *,
    expected_revision: str,
    sentinel_title: str,
    scratch_root: Path | None = None,
) -> RestoreDrillResult:
    """Restore into a GUID temp directory and verify without touching live data."""
    backup_path = Path(backup).resolve()
    prefix = f"foodbot-restore-{uuid4().hex}-"
    with tempfile.TemporaryDirectory(prefix=prefix, dir=scratch_root) as temporary:
        restored = Path(temporary) / "restored.db"
        _restore_disposable_copy(backup_path, restored)
        integrity, violations, revision = _verify_restored_database(
            restored,
            expected_revision=expected_revision,
            sentinel_title=sentinel_title,
        )
    return RestoreDrillResult(
        backup_name=backup_path.name,
        integrity_check=integrity,
        foreign_key_violations=violations,
        alembic_revision=revision,
    )


def _migration_config(database: Path) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "app/db/migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    return config


def run_self_test() -> RestoreDrillResult:
    prefix = f"foodbot-task12-{uuid4().hex}-"
    with tempfile.TemporaryDirectory(prefix=prefix) as temporary:
        workspace = Path(temporary)
        source = workspace / "source.db"
        backup = workspace / "backup.db"
        sentinel = f"task12-sentinel-{uuid4().hex}"
        config = _migration_config(source)
        command.upgrade(config, "head")
        head = ScriptDirectory.from_config(config).get_current_head()
        if head is None:
            raise RestoreDrillError("alembic head is missing")
        with closing(sqlite3.connect(source)) as connection:
            connection.execute("INSERT INTO families (title) VALUES (?)", (sentinel,))
            connection.commit()
        create_verified_backup(source, backup)
        return run_restore_drill(
            backup,
            expected_revision=head,
            sentinel_title=sentinel,
            scratch_root=workspace,
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Perform a disposable, read-only-evidence SQLite restore drill."
    )
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--expected-revision")
    parser.add_argument("--sentinel-title")
    args = parser.parse_args()
    try:
        if args.self_test:
            if args.backup or args.expected_revision or args.sentinel_title:
                parser.error("--self-test cannot be combined with backup arguments")
            result = run_self_test()
        else:
            if not args.backup or not args.expected_revision or not args.sentinel_title:
                parser.error(
                    "--backup, --expected-revision, and --sentinel-title are required"
                )
            result = run_restore_drill(
                args.backup,
                expected_revision=args.expected_revision,
                sentinel_title=args.sentinel_title,
            )
    except RestoreDrillError:
        print('{"reason":"restore_verification_failed","status":"error"}')
        return 1
    print(json.dumps(result.to_payload(), separators=(",", ":"), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
