import os
from io import BufferedWriter
from pathlib import Path
from uuid import uuid4

from aiogram.types import Message

from app.services.upload_policy import UploadMetadata, UploadRejected


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}


class UnsupportedFileTypeError(ValueError):
    pass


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
    def __init__(self, upload_dir: Path, max_size_bytes: int):
        self.upload_dir = upload_dir
        self.max_size_bytes = max_size_bytes
        self.upload_dir.mkdir(parents=True, exist_ok=True)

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
