from pathlib import Path
from uuid import uuid4

from aiogram.types import Message

from app.services.upload_policy import UploadMetadata


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}


class UnsupportedFileTypeError(ValueError):
    pass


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
        await message.bot.download_file(file.file_path, destination=path)
        return path
