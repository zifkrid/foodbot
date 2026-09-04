import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from aiogram.types import Message

if TYPE_CHECKING:
    from app.config import Settings


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}


class UnsupportedFileTypeError(ValueError):
    pass


@dataclass(frozen=True)
class StoredFile:
    local_path: Path
    source_uri: str
    temporary: bool


async def _download_message(message: Message, target_dir: Path, max_size_bytes: int) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    if message.document:
        filename = message.document.file_name or ""
        suffix = Path(filename).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            raise UnsupportedFileTypeError(suffix)
        if message.document.file_size and message.document.file_size > max_size_bytes:
            raise ValueError("Файл слишком большой.")
        file = await message.bot.get_file(message.document.file_id)
    elif message.photo:
        suffix = ".jpg"
        photo = message.photo[-1]
        if photo.file_size and photo.file_size > max_size_bytes:
            raise ValueError("Файл слишком большой.")
        file = await message.bot.get_file(photo.file_id)
    else:
        raise UnsupportedFileTypeError("")

    path = target_dir / f"{uuid4().hex}{suffix}"
    await message.bot.download_file(file.file_path, destination=path)
    return path


class LocalFileStorage:
    def __init__(self, upload_dir: Path, max_size_bytes: int):
        self.upload_dir = upload_dir
        self.max_size_bytes = max_size_bytes
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    async def save_from_message(self, message: Message) -> StoredFile:
        path = await _download_message(message, self.upload_dir, self.max_size_bytes)
        return StoredFile(local_path=path, source_uri=str(path), temporary=False)


class S3FileStorage:
    def __init__(
        self,
        temp_dir: Path,
        max_size_bytes: int,
        bucket: str,
        object_prefix: str,
        client: Any,
    ) -> None:
        self.temp_dir = temp_dir
        self.max_size_bytes = max_size_bytes
        self.bucket = bucket
        self.object_prefix = object_prefix.strip("/")
        self.client = client

    async def save_from_message(self, message: Message) -> StoredFile:
        path = await _download_message(message, self.temp_dir, self.max_size_bytes)
        date_path = datetime.now(UTC).strftime("%Y/%m")
        key_parts = [part for part in (self.object_prefix, date_path, path.name) if part]
        key = "/".join(key_parts)
        try:
            await asyncio.to_thread(self.client.upload_file, str(path), self.bucket, key)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return StoredFile(
            local_path=path,
            source_uri=f"s3://{self.bucket}/{key}",
            temporary=True,
        )


def create_file_storage(config: "Settings", client: Any | None = None) -> LocalFileStorage | S3FileStorage:
    if config.file_storage_backend == "local":
        return LocalFileStorage(config.upload_dir, config.max_upload_size_bytes)

    if client is None:
        import boto3
        from botocore.config import Config

        client = boto3.client(
            "s3",
            endpoint_url=config.s3_endpoint_url,
            region_name=config.s3_region,
            aws_access_key_id=config.s3_access_key_id,
            aws_secret_access_key=config.s3_secret_access_key,
            config=Config(s3={"addressing_style": "path"}),
        )
    return S3FileStorage(
        temp_dir=config.upload_dir,
        max_size_bytes=config.max_upload_size_bytes,
        bucket=config.s3_bucket or "",
        object_prefix=config.s3_object_prefix,
        client=client,
    )


def cleanup_stored_files(files: list[StoredFile]) -> None:
    for stored_file in files:
        if stored_file.temporary:
            stored_file.local_path.unlink(missing_ok=True)


# Backward-compatible name for callers that still explicitly request local storage.
FileStorage = LocalFileStorage
