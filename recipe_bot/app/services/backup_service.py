import argparse
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.engine import make_url


class BackupVerificationError(RuntimeError):
    """Raised when a copied SQLite database fails structural verification."""


@dataclass(frozen=True)
class BackupResult:
    destination: Path
    integrity_check: str
    foreign_key_violations: int


def _read_only_uri(path: Path) -> str:
    return f"{path.resolve().as_uri()}?mode=ro"


def sqlite_path_from_url(database_url: str) -> Path:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise ValueError("Verified file backup requires a file-backed SQLite DATABASE_URL")
    return Path(url.database)


def create_verified_backup(source: Path, destination: Path) -> BackupResult:
    """Create and verify a transactionally consistent SQLite online backup."""
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if not source.is_file():
        raise FileNotFoundError(f"SQLite source does not exist: {source}")
    if source == destination:
        raise ValueError("Backup destination must differ from the source")
    if destination.exists():
        raise FileExistsError(f"Backup destination already exists: {destination}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(
            sqlite3.connect(_read_only_uri(source), uri=True, timeout=10)
        ) as source_connection:
            with closing(sqlite3.connect(destination, timeout=10)) as destination_connection:
                source_connection.backup(destination_connection, pages=256, sleep=0.05)

        with closing(
            sqlite3.connect(_read_only_uri(destination), uri=True, timeout=10)
        ) as verification:
            integrity_row = verification.execute("PRAGMA integrity_check").fetchone()
            integrity = str(integrity_row[0]) if integrity_row else "missing result"
            if integrity != "ok":
                raise BackupVerificationError(f"integrity_check failed: {integrity}")

            foreign_key_violations = len(verification.execute("PRAGMA foreign_key_check").fetchall())
            if foreign_key_violations:
                raise BackupVerificationError(
                    f"foreign_key_check reported {foreign_key_violations} violation(s)"
                )
    except Exception:
        destination.unlink(missing_ok=True)
        raise

    return BackupResult(
        destination=destination,
        integrity_check=integrity,
        foreign_key_violations=foreign_key_violations,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Create and verify a SQLite online backup.")
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    result = create_verified_backup(args.source, args.destination)
    print(
        f"Verified backup: {result.destination} "
        f"(integrity_check={result.integrity_check}, "
        f"foreign_key_violations={result.foreign_key_violations})"
    )


if __name__ == "__main__":
    main()
