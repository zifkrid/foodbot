from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.services import file_storage


class FakeBot:
    def __init__(self, payload: bytes = b"image-bytes") -> None:
        self.payload = payload

    async def get_file(self, file_id: str):
        return SimpleNamespace(file_path=f"telegram/{file_id}.jpg")

    async def download_file(self, file_path: str, destination: Path) -> None:
        destination.write_bytes(self.payload)


class FakeS3Client:
    def __init__(self) -> None:
        self.uploads: list[tuple[bytes, str, str]] = []

    def upload_file(self, filename: str, bucket: str, key: str) -> None:
        self.uploads.append((Path(filename).read_bytes(), bucket, key))


class FailingS3Client:
    def upload_file(self, filename: str, bucket: str, key: str) -> None:
        raise ConnectionError("S3 unavailable")


def photo_message(payload: bytes = b"image-bytes"):
    photo = SimpleNamespace(file_id="photo-id", file_size=len(payload))
    return SimpleNamespace(document=None, photo=[photo], bot=FakeBot(payload))


@pytest.mark.asyncio
async def test_local_storage_keeps_file_for_future_reads(tmp_path: Path) -> None:
    storage = file_storage.LocalFileStorage(tmp_path, max_size_bytes=1024)

    stored = await storage.save_from_message(photo_message())

    assert stored.local_path.read_bytes() == b"image-bytes"
    assert stored.source_uri == str(stored.local_path)
    assert stored.temporary is False


@pytest.mark.asyncio
async def test_s3_storage_uploads_private_object_and_returns_uri(tmp_path: Path) -> None:
    client = FakeS3Client()
    storage = file_storage.S3FileStorage(
        temp_dir=tmp_path,
        max_size_bytes=1024,
        bucket="foodbot-demo",
        object_prefix="recipes",
        client=client,
    )

    stored = await storage.save_from_message(photo_message())

    payload, bucket, key = client.uploads[0]
    assert payload == b"image-bytes"
    assert bucket == "foodbot-demo"
    assert key.startswith("recipes/")
    assert key.endswith(".jpg")
    assert stored.source_uri == f"s3://foodbot-demo/{key}"
    assert stored.temporary is True


@pytest.mark.asyncio
async def test_s3_storage_removes_staged_file_when_upload_fails(tmp_path: Path) -> None:
    storage = file_storage.S3FileStorage(
        temp_dir=tmp_path,
        max_size_bytes=1024,
        bucket="foodbot-demo",
        object_prefix="recipes",
        client=FailingS3Client(),
    )

    with pytest.raises(ConnectionError, match="S3 unavailable"):
        await storage.save_from_message(photo_message())

    assert list(tmp_path.iterdir()) == []


def test_storage_factory_selects_s3_backend(tmp_path: Path) -> None:
    settings = Settings(
        BOT_TOKEN="token",
        OWNER_TELEGRAM_USER_ID=1,
        FILE_STORAGE_BACKEND="s3",
        UPLOAD_DIR=tmp_path,
        S3_BUCKET="foodbot-demo",
        S3_ACCESS_KEY_ID="tenant:key",
        S3_SECRET_ACCESS_KEY="secret",
    )

    storage = file_storage.create_file_storage(settings, client=FakeS3Client())

    assert isinstance(storage, file_storage.S3FileStorage)


def test_cleanup_removes_only_temporary_files(tmp_path: Path) -> None:
    temporary = tmp_path / "temporary.jpg"
    persistent = tmp_path / "persistent.jpg"
    temporary.write_bytes(b"temp")
    persistent.write_bytes(b"keep")

    file_storage.cleanup_stored_files(
        [
            file_storage.StoredFile(temporary, "s3://bucket/temporary.jpg", True),
            file_storage.StoredFile(persistent, str(persistent), False),
        ]
    )

    assert not temporary.exists()
    assert persistent.read_bytes() == b"keep"
