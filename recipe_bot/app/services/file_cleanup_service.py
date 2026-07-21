from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Mapping, Sequence

from app.services.file_storage import FileStorage, SOURCE_ID_PATTERN, SUPPORTED_EXTENSIONS


DELETE_RETENTION = timedelta(days=7)


@dataclass(frozen=True)
class SourceOwnershipSnapshot:
    recipe_owners: Mapping[str, frozenset[int]]
    draft_owners: Mapping[str, frozenset[str]]
    diagnostics: tuple[str, ...] = ()

    def owns(self, source_id: str) -> bool:
        return bool(self.recipe_owners.get(source_id) or self.draft_owners.get(source_id))

    def recipe_owner(self, source_id: str) -> int | None:
        owners = self.recipe_owners.get(source_id, frozenset())
        return next(iter(owners)) if len(owners) == 1 else None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _timestamp(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, UTC)


class FileCleanupService:
    """Crash-safe reconciliation for uploaded source files and lifecycle records."""

    def __init__(
        self,
        upload_dir: Path,
        *,
        default_grace: timedelta = timedelta(0),
    ) -> None:
        # Read-only construction is intentional: a dry-run must create nothing.
        self.storage = FileStorage(upload_dir, max_size_bytes=1, create_dirs=False)
        self.default_grace = default_grace
        self.diagnostics: list[str] = []

    def schedule_cleanup(
        self,
        source_id: str,
        reason: str,
        *,
        grace: timedelta | None = None,
        now: datetime | None = None,
    ) -> None:
        if not reason.strip():
            raise ValueError("Cleanup reason is required.")
        current = _as_utc(now or datetime.now(UTC))
        delay = self.default_grace if grace is None else grace
        if delay < timedelta(0):
            raise ValueError("Cleanup grace period cannot be negative.")
        with self.storage.source_lock(source_id):
            record = self.storage._read_record(source_id)
            record.update(
                {
                    "status": "cleanup_pending",
                    "cleanup_reason": reason,
                    "cleanup_scheduled_at": current.isoformat(),
                    "cleanup_eligible_at": (current + delay).isoformat(),
                }
            )
            self.storage._write_record(record)

    def scan_orphans(
        self,
        *,
        max_age: timedelta,
        dry_run: bool,
        now: datetime | None = None,
        active_sources: Mapping[str, int] | SourceOwnershipSnapshot | None = None,
        active_recipe_ids: set[int] | None = None,
        promoted_retention: timedelta = DELETE_RETENTION,
    ) -> list[str]:
        """Reconcile a complete source ownership snapshot with disk state.

        ``active_recipe_ids`` is accepted only for compatibility with older callers;
        it cannot safely identify post-commit quarantines and therefore never enables
        destructive orphan reconciliation.
        """
        if max_age < timedelta(0) or promoted_retention < timedelta(0):
            raise ValueError("Cleanup age and retention cannot be negative.")
        if not dry_run and active_sources is None:
            raise ValueError("A complete ownership snapshot is required for destructive cleanup.")
        if (
            not dry_run
            and isinstance(active_sources, SourceOwnershipSnapshot)
            and active_sources.diagnostics
        ):
            raise ValueError(
                "Cannot apply cleanup with an incomplete ownership snapshot."
            )
        self.diagnostics = []
        current = _as_utc(now or datetime.now(UTC))
        complete_owners = active_sources
        if isinstance(active_sources, SourceOwnershipSnapshot):
            self.diagnostics.extend(active_sources.diagnostics)
        if active_sources is None and active_recipe_ids is not None:
            self.diagnostics.append(
                "legacy recipe-id snapshot is incomplete; destructive orphan cleanup disabled"
            )

        source_ids = self._inventory_source_ids()
        changed: list[str] = []
        for source_id in sorted(source_ids):
            if dry_run:
                if self._would_change(
                    source_id, current, max_age, complete_owners, promoted_retention
                ):
                    changed.append(source_id)
                continue
            if complete_owners is None:
                # Explicit cleanup records are durable and safe without DB ownership;
                # inferred orphan deletion is not.
                owner_view: Mapping[str, int] | None = None
            else:
                owner_view = complete_owners
            if self._apply_source(
                source_id, current, max_age, owner_view, promoted_retention
            ):
                changed.append(source_id)
        return changed

    def source_ids_from_paths(self, paths: str) -> list[str]:
        source_ids: list[str] = []
        if not self.storage.upload_dir.exists():
            return source_ids
        self.storage._validate_storage_root(create=False)
        root = self.storage.upload_dir.resolve()
        sources_root = self.storage.sources_dir.resolve()
        for raw_path in paths.splitlines():
            raw_path = raw_path.strip()
            if not raw_path:
                continue
            candidate = Path(raw_path)
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if candidate.is_symlink():
                continue
            managed_parent = resolved.parent in {sources_root, root}
            if (
                managed_parent
                and SOURCE_ID_PATTERN.fullmatch(resolved.stem)
                and resolved.suffix.lower() in SUPPORTED_EXTENSIONS
            ):
                source_ids.append(resolved.stem)
        return source_ids

    def _inventory_source_ids(self) -> set[str]:
        source_ids: set[str] = set()
        root = self.storage.upload_dir
        if not root.exists():
            return source_ids
        self.storage._validate_storage_root(create=False)

        lifecycle = self.storage.lifecycle_dir
        if lifecycle.exists():
            for path in lifecycle.iterdir():
                if path.is_symlink():
                    self.diagnostics.append(f"symlink lifecycle entry rejected: {path.name}")
                    continue
                if path.suffix == ".json" and SOURCE_ID_PATTERN.fullmatch(path.stem):
                    source_ids.add(path.stem)
                    try:
                        self.storage._read_record(path.stem)
                    except ValueError:
                        self.diagnostics.append(f"invalid lifecycle record: {path.stem}")
                elif path.name.endswith(".part"):
                    self.diagnostics.append(f"lifecycle partial file requires recovery: {path.name}")
                    match = re.search(r"[0-9a-f]{32}", path.name)
                    if match is not None:
                        source_ids.add(match.group(0))

        for directory, label in (
            (self.storage.quarantine_dir, "quarantine"),
            (self.storage.sources_dir, "sources"),
        ):
            if not directory.exists():
                continue
            for path in directory.iterdir():
                if path.is_symlink():
                    self.diagnostics.append(f"symlink {label} entry rejected: {path.name}")
                    continue
                parsed = self._source_from_filename(path.name)
                if parsed is not None:
                    source_ids.add(parsed[0])
                    if not self.storage._record_path(parsed[0]).exists():
                        self.diagnostics.append(
                            f"{label} source missing lifecycle record: {parsed[0]}"
                        )
                elif path.name.endswith(".part"):
                    match = re.search(r"[0-9a-f]{32}", path.name)
                    embedded = match.group(0) if match is not None else path.name
                    if match is not None:
                        source_ids.add(embedded)
                    self.diagnostics.append(
                        f"{label} partial file requires recovery: {embedded}"
                    )

        # Task 7's pre-lifecycle storage wrote UUID-named files in the upload root.
        for path in root.iterdir():
            if path.is_dir() or path.is_symlink():
                continue
            parsed = self._source_from_filename(path.name)
            if parsed is not None:
                source_ids.add(parsed[0])
                if not self.storage._record_path(parsed[0]).exists():
                    self.diagnostics.append(
                        f"legacy source missing lifecycle record: {parsed[0]}"
                    )
            elif path.name.endswith(".part"):
                self.diagnostics.append(f"legacy partial file requires recovery: {path.name}")
                match = re.search(r"[0-9a-f]{32}", path.name)
                if match is not None:
                    source_ids.add(match.group(0))
        return source_ids

    @staticmethod
    def _source_from_filename(name: str) -> tuple[str, str] | None:
        path = Path(name)
        source_id = path.stem
        suffix = path.suffix.lower()
        if SOURCE_ID_PATTERN.fullmatch(source_id) and suffix in SUPPORTED_EXTENSIONS:
            return source_id, suffix
        return None

    def _read_record_safe(self, source_id: str) -> dict[str, object] | None:
        try:
            return self.storage._read_record(source_id)
        except ValueError:
            path = self.storage._record_path(source_id)
            if path.exists():
                self.diagnostics.append(f"invalid lifecycle record: {source_id}")
            return None

    def _physical(self, source_id: str, record: dict[str, object] | None):
        suffixes: Sequence[str]
        if record is not None and str(record.get("suffix", "")) in SUPPORTED_EXTENSIONS:
            suffixes = (str(record["suffix"]),)
        else:
            suffixes = tuple(sorted(SUPPORTED_EXTENSIONS))
        for suffix in suffixes:
            handle = self.storage._handle(source_id, suffix)
            legacy = self.storage.legacy_path(source_id, suffix)
            if handle.quarantine_path.exists() or handle.final_path.exists() or legacy.exists():
                return handle, legacy
        return self.storage._handle(source_id, suffixes[0]), self.storage.legacy_path(
            source_id, suffixes[0]
        )

    def _would_change(
        self,
        source_id: str,
        current: datetime,
        max_age: timedelta,
        active_sources: Mapping[str, int] | SourceOwnershipSnapshot | None,
        promoted_retention: timedelta,
    ) -> bool:
        record = self._read_record_safe(source_id)
        handle, legacy = self._physical(source_id, record)
        active, owner = self._owner(active_sources, source_id)
        if active:
            return record is None or record.get("status") != "promoted" or not handle.final_path.exists()
        if record is None:
            record_path = self.storage._record_path(source_id)
            if record_path.exists():
                return _timestamp(record_path) <= current - max_age
            paths = [
                path
                for path in (handle.quarantine_path, handle.final_path, legacy, *self._debris_paths(source_id))
                if path.exists() and not path.is_symlink()
            ]
            return bool(paths) and min(_timestamp(path) for path in paths) <= current - max_age
        status = record.get("status")
        if status == "cleanup_pending":
            return self._date(record, "cleanup_eligible_at") <= current
        if active_sources is None:
            return False
        if status == "quarantined":
            return self._date(record, "created_at") <= current - max_age
        if status == "promotion_pending":
            return self._date(record, "promotion_requested_at") <= current - max_age
        if status == "promoted":
            promoted_at = self._date(record, "promoted_at")
            return promoted_at <= current
        if status == "orphaned":
            return self._date(record, "cleanup_eligible_at") <= current
        return legacy.exists() and _timestamp(legacy) <= current - max_age

    def _apply_source(
        self,
        source_id: str,
        current: datetime,
        max_age: timedelta,
        active_sources: Mapping[str, int] | SourceOwnershipSnapshot | None,
        promoted_retention: timedelta,
    ) -> bool:
        with self.storage.source_lock(source_id):
            # Re-read under the same lock used by promotion and scheduling.
            record = self._read_record_safe(source_id)
            handle, legacy = self._physical(source_id, record)
            active, owner = self._owner(active_sources, source_id)
            if active and owner is None:
                # Active draft or ambiguous multi-recipe ownership: protect and report.
                if isinstance(active_sources, SourceOwnershipSnapshot) and len(
                    active_sources.recipe_owners.get(source_id, frozenset())
                ) > 1:
                    self.diagnostics.append(f"multiple active recipe owners: {source_id}")
                return False
            if owner is not None:
                return self._recover_active(source_id, owner, record, handle, legacy, current)
            if record is None:
                record_path = self.storage._record_path(source_id)
                if record_path.exists():
                    if _timestamp(record_path) <= current - max_age:
                        self._quarantine_corrupt_record(source_id, record_path, current)
                        return True
                    return False
                persistent = [
                    path
                    for path in (handle.final_path, legacy)
                    if path.exists() and not path.is_symlink()
                ]
                if persistent and min(_timestamp(path) for path in persistent) <= current - max_age:
                    evidence = persistent[0]
                    orphaned: dict[str, object] = {
                        "source_id": source_id,
                        "suffix": evidence.suffix.lower(),
                        "status": "orphaned",
                        "orphan_detected_at": current.isoformat(),
                        "cleanup_eligible_at": (current + promoted_retention).isoformat(),
                    }
                    if evidence.parent == self.storage.upload_dir:
                        orphaned["location"] = "legacy"
                    self.storage._write_record(orphaned)
                    return True
                paths = [
                    path
                    for path in (handle.quarantine_path, *self._debris_paths(source_id))
                    if path.exists() and not path.is_symlink()
                ]
                if paths and min(_timestamp(path) for path in paths) <= current - max_age:
                    for path in paths:
                        if _timestamp(path) <= current - max_age:
                            path.unlink(missing_ok=True)
                    return True
                return False

            status = record.get("status")
            if status == "cleanup_pending":
                if self._date(record, "cleanup_eligible_at") <= current:
                    self._remove_locked(source_id, handle, legacy)
                    return True
                return False
            if active_sources is None:
                return False
            if status == "quarantined":
                if self._date(record, "created_at") <= current - max_age:
                    self._remove_locked(source_id, handle, legacy)
                    return True
                return False
            if status == "promotion_pending":
                requested = self._date(record, "promotion_requested_at")
                if requested <= current - max_age:
                    record.update(
                        {
                            "status": "orphaned",
                            "orphan_detected_at": current.isoformat(),
                            "cleanup_eligible_at": (current + promoted_retention).isoformat(),
                        }
                    )
                    self.storage._write_record(record)
                    return True
                return False
            if status == "promoted":
                promoted_at = self._date(record, "promoted_at")
                if promoted_at > current:
                    return False
                record.update(
                    {
                        "status": "orphaned",
                        "orphan_detected_at": current.isoformat(),
                        "cleanup_eligible_at": (current + promoted_retention).isoformat(),
                    }
                )
                self.storage._write_record(record)
                return True
            if status == "orphaned" and self._date(record, "cleanup_eligible_at") <= current:
                self._remove_locked(source_id, handle, legacy)
                return True
            return False

    def _recover_active(
        self,
        source_id: str,
        recipe_id: int,
        record: dict[str, object] | None,
        handle,
        legacy: Path,
        current: datetime,
    ) -> bool:
        if record is None:
            corrupt = self.storage._record_path(source_id)
            if corrupt.exists():
                self._quarantine_corrupt_record(source_id, corrupt, current)
            if legacy.exists():
                self.storage._write_record(
                    {
                        "source_id": source_id,
                        "suffix": legacy.suffix.lower(),
                        "status": "promoted",
                        "recipe_id": recipe_id,
                        "promoted_at": current.isoformat(),
                        "location": "legacy",
                    }
                )
                return True
            physical = handle.quarantine_path if handle.quarantine_path.exists() else handle.final_path
            if not physical.exists():
                self.diagnostics.append(f"active source file is missing: {source_id}")
                return False
            record = {
                "source_id": source_id,
                "suffix": physical.suffix.lower(),
                "status": "promotion_pending",
                "promotion_requested_at": current.isoformat(),
            }
            self.storage._write_record(record)
        if legacy.exists():
            changed = record.get("status") != "promoted" or int(record.get("recipe_id", -1)) != recipe_id
            record.update(
                {
                    "status": "promoted",
                    "recipe_id": recipe_id,
                    "promoted_at": str(record.get("promoted_at") or current.isoformat()),
                    "location": "legacy",
                }
            )
            self.storage._write_record(record)
            return changed
        if handle.final_path.exists() and record.get("status") == "promoted" and int(
            record.get("recipe_id", -1)
        ) == recipe_id:
            return False
        self.storage._promote_locked(handle, recipe_id, record)
        return True

    def _remove_locked(self, source_id: str, handle, legacy: Path) -> None:
        # Eligibility and ownership were revalidated immediately before these unlinks.
        handle.quarantine_path.unlink(missing_ok=True)
        handle.final_path.unlink(missing_ok=True)
        legacy.unlink(missing_ok=True)
        self.storage._record_path(source_id).unlink(missing_ok=True)

    def _debris_paths(self, source_id: str) -> list[Path]:
        paths: list[Path] = []
        for directory in (
            self.storage.upload_dir,
            self.storage.quarantine_dir,
            self.storage.lifecycle_dir,
        ):
            if not directory.exists():
                continue
            paths.extend(
                path
                for path in directory.glob(f"*{source_id}*.part")
                if path.is_file() and not path.is_symlink()
            )
        return paths

    def _quarantine_corrupt_record(
        self, source_id: str, path: Path, current: datetime
    ) -> Path:
        destination = path.with_name(
            f"{path.name}.corrupt-{int(current.timestamp())}"
        )
        os.replace(path, destination)
        self.diagnostics.append(
            f"corrupt lifecycle record quarantined for recovery: {source_id}"
        )
        return destination

    @staticmethod
    def _date(record: Mapping[str, object], key: str) -> datetime:
        return _as_utc(datetime.fromisoformat(str(record[key])))

    @staticmethod
    def _owner(
        active_sources: Mapping[str, int] | SourceOwnershipSnapshot | None,
        source_id: str,
    ) -> tuple[bool, int | None]:
        if active_sources is None:
            return False, None
        if isinstance(active_sources, SourceOwnershipSnapshot):
            return active_sources.owns(source_id), active_sources.recipe_owner(source_id)
        owner = active_sources.get(source_id)
        return owner is not None, owner


async def active_source_owners(cleanup: FileCleanupService) -> SourceOwnershipSnapshot:
    """Return the complete global DB ownership snapshot used by the runner."""
    from sqlalchemy import select

    from app.db.database import session_maker
    from app.db.models import DraftStatus, Recipe, RecipeDraft

    recipe_owners: dict[str, set[int]] = {}
    draft_owners: dict[str, set[str]] = {}
    diagnostics: list[str] = []
    async with session_maker() as session:
        rows = await session.execute(select(Recipe.id, Recipe.source_file_path))
        for recipe_id, paths in rows:
            source_ids = cleanup.source_ids_from_paths(str(paths))
            if not source_ids and str(paths).strip():
                diagnostics.append(f"unparsed recipe source paths for recipe {recipe_id}")
            for source_id in source_ids:
                recipe_owners.setdefault(source_id, set()).add(int(recipe_id))
        current = datetime.now(UTC).replace(tzinfo=None)
        drafts = await session.execute(
            select(
                RecipeDraft.id,
                RecipeDraft.status,
                RecipeDraft.payload,
                RecipeDraft.source_file_paths,
            ).where(
                RecipeDraft.status.in_([DraftStatus.REVIEWING, DraftStatus.SAVING]),
                RecipeDraft.expires_at > current,
            )
        )
        for draft_id, _status, payload, paths in drafts:
            source_ids: set[str] = set()
            try:
                source_ids.update(
                    handle.source_id for handle in cleanup.storage.handles_from_payload(payload)
                )
            except ValueError:
                diagnostics.append(f"invalid lifecycle payload for active draft {draft_id}")
            source_ids.update(cleanup.source_ids_from_paths(str(paths)))
            if not source_ids and str(paths).strip():
                diagnostics.append(f"unparsed source paths for active draft {draft_id}")
            for source_id in source_ids:
                draft_owners.setdefault(source_id, set()).add(str(draft_id))
    return SourceOwnershipSnapshot(
        recipe_owners={key: frozenset(value) for key, value in recipe_owners.items()},
        draft_owners={key: frozenset(value) for key, value in draft_owners.items()},
        diagnostics=tuple(diagnostics),
    )


async def run_cleanup(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reconcile recipe source files.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--max-age-hours", type=float, default=24.0)
    parser.add_argument("--retention-days", type=float, default=None)
    args = parser.parse_args(argv)
    if args.max_age_hours < 0 or (args.retention_days is not None and args.retention_days < 0):
        parser.error("age and retention values must be non-negative")

    from app.config import settings
    from app.db.database import init_db

    await init_db()
    cleanup = FileCleanupService(settings.upload_dir)
    retention_days = (
        settings.source_delete_retention_days
        if args.retention_days is None
        else args.retention_days
    )

    def execute(owners) -> list[str]:
        return cleanup.scan_orphans(
            max_age=timedelta(hours=args.max_age_hours),
            dry_run=args.dry_run,
            active_sources=owners,
            promoted_retention=timedelta(days=retention_days),
        )

    if args.dry_run:
        owners = await active_source_owners(cleanup)
        changed = await asyncio.to_thread(execute, owners)
    else:
        singleton = await asyncio.to_thread(cleanup.storage.acquire_lifecycle_lock)
        try:
            # The ownership snapshot is taken only after acquiring the same lock
            # held across upload commit/promotion and delete intent/commit.
            owners = await active_source_owners(cleanup)
            changed = await asyncio.to_thread(execute, owners)
        finally:
            await asyncio.to_thread(singleton.release)
    print(json.dumps({"mode": "dry-run" if args.dry_run else "apply", "sources": changed}))
    for diagnostic in cleanup.diagnostics:
        print(f"WARNING: {diagnostic}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return asyncio.run(run_cleanup(argv))
    except (OSError, TimeoutError, ValueError) as exc:
        print(f"cleanup failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
