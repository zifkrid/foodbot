from pathlib import Path
from uuid import uuid4

from aiogram.types import Message


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}


class UnsupportedFileTypeError(ValueError):
    pass


class FileStorage:
    def __init__(self, upload_dir: Path, max_size_bytes: int):
        self.upload_dir = upload_dir
        self.max_size_bytes = max_size_bytes
        self.upload_dir.mkdir(parents=True, exist_ok=True)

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
