import os
import json
import re
import asyncio
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BufferedWriter
from pathlib import Path
from uuid import uuid4

from aiogram.types import Message

from app.services.upload_policy import UploadMetadata, UploadRejected
from app.utils.process_lock import ProcessLock, ProcessLockError


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}
SOURCE_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")


class UnsupportedFileTypeError(ValueError):
    pass


class InvalidUploadHandleError(ValueError):
    """Persisted draft lifecycle data is malformed and needs operator recovery."""


@dataclass(frozen=True)
class UploadHandle:
    source_id: str
    suffix: str
    quarantine_path: Path
    final_path: Path

    def to_data(self) -> dict[str, str]:
        return {"source_id": self.source_id, "suffix": self.suffix}


@dataclass(frozen=True)
class StoredSource:
    source_id: str
    path: Path
    recipe_id: int


class _BoundedWriter:
    def __init__(self, destination: BufferedWriter, max_bytes: int) -> None:
        self._destination = destination
        self._max_bytes = max_bytes
        self.bytes_written = 0

    def write(self, chunk: bytes) -> int:
        next_size = self.bytes_written + len(chunk)
        if next_size > self._max_bytes:
            raise UploadRejected("Actual file size exceeds the upload limit.")
        written = self._destination.write(chunk)
        self.bytes_written += written
        return written

    def flush(self) -> None:
        self._destination.flush()

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._destination.seek(offset, whence)


class FileStorage:
    MANAGED_DIRECTORY_NAMES = ("quarantine", "sources", "lifecycle", ".locks")

    def __init__(self, upload_dir: Path, max_size_bytes: int, *, create_dirs: bool = True):
        self.upload_dir = Path(upload_dir)
        self.max_size_bytes = max_size_bytes
        self._validate_storage_root(create=create_dirs)

    @property
    def quarantine_dir(self) -> Path:
        return self.upload_dir / "quarantine"

    @property
    def sources_dir(self) -> Path:
        return self.upload_dir / "sources"

    @property
    def lifecycle_dir(self) -> Path:
        return self.upload_dir / "lifecycle"

    @property
    def locks_dir(self) -> Path:
        return self.upload_dir / ".locks"

    @staticmethod
    def metadata_from_message(message: Message) -> UploadMetadata:
        if message.document:
            return UploadMetadata(
                file_name=message.document.file_name or "",
                mime_type=message.document.mime_type,
                declared_size=message.document.file_size,
            )
        if message.photo:
            photo = message.photo[-1]
            return UploadMetadata(
                file_name="telegram-photo.jpg",
                mime_type="image/jpeg",
                declared_size=photo.file_size,
            )
        raise UnsupportedFileTypeError("")

    async def save_from_message(self, message: Message) -> Path:
        if message.document:
            filename = message.document.file_name or ""
            suffix = Path(filename).suffix.lower()
            if suffix not in SUPPORTED_EXTENSIONS:
                raise UnsupportedFileTypeError(suffix)
            if message.document.file_size and message.document.file_size > self.max_size_bytes:
                raise ValueError("Файл слишком большой.")
            file = await message.bot.get_file(message.document.file_id)
        elif message.photo:
            suffix = ".jpg"
            photo = message.photo[-1]
            if photo.file_size and photo.file_size > self.max_size_bytes:
                raise ValueError("Файл слишком большой.")
            file = await message.bot.get_file(photo.file_id)
        else:
            raise UnsupportedFileTypeError("")

        path = self.upload_dir / f"{uuid4().hex}{suffix}"
        quarantine = path.with_name(f".{path.name}.part")
        try:
            with quarantine.open("xb") as destination:
                bounded = _BoundedWriter(destination, self.max_size_bytes)
                await message.bot.download_file(
                    file.file_path,
                    destination=bounded,
                    seek=False,
                )
            os.replace(quarantine, path)
            return path
        except BaseException:
            quarantine.unlink(missing_ok=True)
            raise

    async def save_quarantined(self, message: Message) -> UploadHandle:
        file, suffix = await self._download_descriptor(message)
        source_id = uuid4().hex
        handle = self._handle(source_id, suffix)
        self.quarantine_dir.mkdir(parents=True, exist_ok=True)
        temporary = handle.quarantine_path.with_name(f".{handle.quarantine_path.name}.part")
        try:
            with temporary.open("xb") as destination:
                bounded = _BoundedWriter(destination, self.max_size_bytes)
                await message.bot.download_file(
                    file.file_path,
                    destination=bounded,
                    seek=False,
                )
                bounded.flush()
                await asyncio.to_thread(os.fsync, destination.fileno())
            await asyncio.to_thread(os.replace, temporary, handle.quarantine_path)
            await asyncio.to_thread(
                self._write_record,
                {
                    "source_id": source_id,
                    "suffix": suffix,
                    "status": "quarantined",
                    "created_at": datetime.now(UTC).isoformat(),
                },
            )
            return handle
        except BaseException:
            temporary.unlink(missing_ok=True)
            handle.quarantine_path.unlink(missing_ok=True)
            self._record_path(source_id).unlink(missing_ok=True)
            self._remove_empty_lifecycle_dirs()
            raise

    def handle_from_data(self, data: dict[str, object]) -> UploadHandle:
        if not isinstance(data, dict):
            raise InvalidUploadHandleError(
                "Saved source metadata is invalid; contact an operator for recovery."
            )
        source_id = str(data.get("source_id", ""))
        suffix = str(data.get("suffix", "")).lower()
        try:
            return self._handle(source_id, suffix)
        except ValueError as exc:
            raise InvalidUploadHandleError(
                "Saved source metadata is invalid; contact an operator for recovery."
            ) from exc

    def handles_from_payload(self, payload: object) -> list[UploadHandle]:
        if not isinstance(payload, dict):
            raise InvalidUploadHandleError(
                "Saved source metadata is invalid; contact an operator for recovery."
            )
        if "source_handles" not in payload:
            return []
        items = payload.get("source_handles")
        if not isinstance(items, list):
            raise InvalidUploadHandleError(
                "Saved source metadata is invalid; contact an operator for recovery."
            )
        return [self.handle_from_data(item) for item in items]

    def request_promotion(self, handle: UploadHandle) -> None:
        """Persist promotion intent before the recipe transaction commits."""
        expected = self._handle(handle.source_id, handle.suffix)
        if handle != expected:
            raise InvalidUploadHandleError("Upload handle needs operator recovery.")
        with self.source_lock(handle.source_id):
            record = self._read_record(handle.source_id)
            if record.get("status") == "promoted":
                return
            if record.get("status") == "cleanup_pending":
                raise ValueError("Upload is already scheduled for cleanup.")
            record.update(
                {
                    "status": "promotion_pending",
                    "promotion_requested_at": datetime.now(UTC).isoformat(),
                }
            )
            record.pop("cleanup_reason", None)
            record.pop("cleanup_eligible_at", None)
            self._write_record(record)

    def promote(self, handle: UploadHandle, recipe_id: int) -> StoredSource:
        expected = self._handle(handle.source_id, handle.suffix)
        if handle != expected:
            raise ValueError("Upload handle paths do not belong to this storage root.")
        if recipe_id <= 0:
            raise ValueError("Recipe id must be positive.")
        with self.source_lock(handle.source_id):
            record = self._read_record(handle.source_id)
            owner = record.get("recipe_id")
            if owner is not None and int(owner) != recipe_id:
                raise ValueError("Source already belongs to a different recipe.")
            if record.get("status") != "promotion_pending":
                record.update(
                    {
                        "status": "promotion_pending",
                        "promotion_requested_at": datetime.now(UTC).isoformat(),
                    }
                )
                self._write_record(record)
            return self._promote_locked(handle, recipe_id, record)

    def _promote_locked(
        self,
        handle: UploadHandle,
        recipe_id: int,
        record: dict[str, object] | None = None,
    ) -> StoredSource:
        self._validate_storage_root(create=True)
        record = record or self._read_record(handle.source_id)
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        if not handle.final_path.exists():
            if not handle.quarantine_path.exists():
                raise FileNotFoundError(f"Quarantined source {handle.source_id} is missing.")
            os.replace(handle.quarantine_path, handle.final_path)
        promoted = {
            **record,
            "source_id": handle.source_id,
            "suffix": handle.suffix,
            "status": "promoted",
            "recipe_id": recipe_id,
            "promoted_at": datetime.now(UTC).isoformat(),
        }
        for key in (
            "promotion_requested_at",
            "cleanup_reason",
            "cleanup_eligible_at",
            "orphan_detected_at",
        ):
            promoted.pop(key, None)
        self._write_record(promoted)
        return StoredSource(handle.source_id, handle.final_path, recipe_id)

    @contextmanager
    def source_lock(self, source_id: str, *, timeout: float = 10.0):
        if not SOURCE_ID_PATTERN.fullmatch(source_id):
            raise ValueError("Invalid source id.")
        self._validate_storage_root(create=True)
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        lock = self._acquire_lock(self.locks_dir / f"{source_id}.lock", timeout)
        try:
            yield
        finally:
            lock.release()

    def acquire_lifecycle_lock(self, *, timeout: float = 10.0) -> ProcessLock:
        self._validate_storage_root(create=True)
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        return self._acquire_lock(self.locks_dir / "lifecycle.lock", timeout)

    @staticmethod
    def _acquire_lock(path: Path, timeout: float) -> ProcessLock:
        lock = ProcessLock(path)
        deadline = time.monotonic() + timeout
        while True:
            try:
                lock.acquire()
                break
            except ProcessLockError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for lifecycle lock {path}.")
                time.sleep(0.01)
        return lock

    async def _download_descriptor(self, message: Message):
        if message.document:
            filename = message.document.file_name or ""
            suffix = Path(filename).suffix.lower()
            if suffix not in SUPPORTED_EXTENSIONS:
                raise UnsupportedFileTypeError(suffix)
            if message.document.file_size and message.document.file_size > self.max_size_bytes:
                raise UploadRejected("Declared file size exceeds the upload limit.")
            return await message.bot.get_file(message.document.file_id), suffix
        if message.photo:
            photo = message.photo[-1]
            if photo.file_size and photo.file_size > self.max_size_bytes:
                raise UploadRejected("Declared file size exceeds the upload limit.")
            return await message.bot.get_file(photo.file_id), ".jpg"
        raise UnsupportedFileTypeError("")

    def _handle(self, source_id: str, suffix: str) -> UploadHandle:
        if not SOURCE_ID_PATTERN.fullmatch(source_id):
            raise ValueError("Invalid source id.")
        if suffix not in SUPPORTED_EXTENSIONS:
            raise ValueError("Invalid source suffix.")
        filename = f"{source_id}{suffix}"
        return UploadHandle(
            source_id=source_id,
            suffix=suffix,
            quarantine_path=self.quarantine_dir / filename,
            final_path=self.sources_dir / filename,
        )

    def legacy_path(self, source_id: str, suffix: str) -> Path:
        self._handle(source_id, suffix)
        return self.upload_dir / f"{source_id}{suffix}"

    def _record_path(self, source_id: str) -> Path:
        if not SOURCE_ID_PATTERN.fullmatch(source_id):
            raise ValueError("Invalid source id.")
        return self.lifecycle_dir / f"{source_id}.json"

    def _read_record(self, source_id: str) -> dict[str, object]:
        path = self._record_path(source_id)
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Lifecycle record for source {source_id} is unavailable.") from exc
        if not isinstance(value, dict):
            raise ValueError(f"Lifecycle record for source {source_id} is invalid.")
        self._validate_record(value, expected_source_id=source_id)
        return value

    def _write_record(self, record: dict[str, object]) -> None:
        source_id = str(record.get("source_id", ""))
        self._validate_record(record, expected_source_id=source_id)
        path = self._record_path(source_id)
        self.lifecycle_dir.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.part")
        try:
            with temporary.open("x", encoding="utf-8") as destination:
                json.dump(record, destination, ensure_ascii=False, sort_keys=True)
                destination.flush()
                os.fsync(destination.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _record_timestamp(record: dict[str, object], key: str) -> datetime:
        value = record.get(key)
        if not isinstance(value, str):
            raise ValueError(f"Lifecycle field {key} must be an ISO timestamp.")
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"Lifecycle field {key} must be an ISO timestamp.") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(f"Lifecycle field {key} must include a timezone.")
        return parsed.astimezone(UTC)

    @classmethod
    def _validate_record(
        cls,
        record: dict[str, object],
        *,
        expected_source_id: str,
    ) -> None:
        source_id = record.get("source_id")
        suffix = record.get("suffix")
        status = record.get("status")
        if source_id != expected_source_id or not isinstance(source_id, str):
            raise ValueError("Lifecycle source id is invalid.")
        if not SOURCE_ID_PATTERN.fullmatch(source_id):
            raise ValueError("Lifecycle source id is invalid.")
        if suffix not in SUPPORTED_EXTENSIONS:
            raise ValueError("Lifecycle source suffix is invalid.")
        if status not in {
            "quarantined",
            "promotion_pending",
            "promoted",
            "cleanup_pending",
            "orphaned",
        }:
            raise ValueError("Lifecycle status is invalid.")
        if status == "quarantined":
            cls._record_timestamp(record, "created_at")
        elif status == "promotion_pending":
            cls._record_timestamp(record, "promotion_requested_at")
        elif status == "promoted":
            recipe_id = record.get("recipe_id")
            if isinstance(recipe_id, bool) or not isinstance(recipe_id, int) or recipe_id <= 0:
                raise ValueError("Promoted lifecycle recipe id must be positive.")
            cls._record_timestamp(record, "promoted_at")
        elif status == "cleanup_pending":
            reason = record.get("cleanup_reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError("Cleanup lifecycle reason is required.")
            scheduled = cls._record_timestamp(record, "cleanup_scheduled_at")
            eligible = cls._record_timestamp(record, "cleanup_eligible_at")
            if eligible < scheduled:
                raise ValueError("Cleanup eligibility precedes scheduling.")
        elif status == "orphaned":
            detected = cls._record_timestamp(record, "orphan_detected_at")
            eligible = cls._record_timestamp(record, "cleanup_eligible_at")
            if eligible < detected:
                raise ValueError("Orphan eligibility precedes detection.")

    def _remove_empty_lifecycle_dirs(self) -> None:
        for directory in (self.lifecycle_dir, self.quarantine_dir):
            try:
                directory.rmdir()
            except OSError:
                pass

    def _validate_storage_root(self, *, create: bool) -> None:
        if self.upload_dir.is_symlink():
            raise ValueError("Upload directory must not be a symlink.")
        if create:
            self.upload_dir.mkdir(parents=True, exist_ok=True)
        if not self.upload_dir.exists():
            return
        trusted_root = self.upload_dir.resolve()
        for name in self.MANAGED_DIRECTORY_NAMES:
            directory = self.upload_dir / name
            if directory.is_symlink():
                raise ValueError(f"Managed directory {name} must not be a symlink.")
            if directory.exists():
                resolved = directory.resolve()
                if resolved.parent != trusted_root:
                    raise ValueError(f"Managed directory {name} escapes the upload root.")
