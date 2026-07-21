import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from pdf2image.exceptions import PDFPopplerTimeoutError
from pydantic import ValidationError

from app.config import Settings
from app.services.file_storage import FileStorage

from app.services.upload_policy import (
    UploadLimits,
    UploadMetadata,
    UploadRejected,
    validate_download,
)


def _image(path: Path, image_format: str = "JPEG", size: tuple[int, int] = (8, 6)) -> Path:
    Image.new("RGB", size, color="white").save(path, format=image_format)
    return path


def test_rejects_extension_that_does_not_match_image_content(tmp_path: Path) -> None:
    path = _image(tmp_path / "recipe.jpg", image_format="PNG")

    with pytest.raises(UploadRejected, match="extension"):
        validate_download(path, UploadMetadata("recipe.jpg", "image/jpeg"))


def test_rejects_mime_that_does_not_match_download(tmp_path: Path) -> None:
    path = _image(tmp_path / "recipe.jpg")

    with pytest.raises(UploadRejected, match="MIME"):
        validate_download(path, UploadMetadata("recipe.jpg", "image/png"))


def test_uses_actual_download_size_instead_of_declared_size(tmp_path: Path) -> None:
    path = _image(tmp_path / "recipe.jpg")
    limits = UploadLimits(max_bytes=path.stat().st_size - 1)

    with pytest.raises(UploadRejected, match="size"):
        validate_download(
            path,
            UploadMetadata("recipe.jpg", "image/jpeg", declared_size=1),
            limits,
        )


def test_rejects_image_over_pixel_limit(tmp_path: Path) -> None:
    path = _image(tmp_path / "recipe.png", image_format="PNG", size=(20, 20))

    with pytest.raises(UploadRejected, match="pixel"):
        validate_download(
            path,
            UploadMetadata("recipe.png", "image/png"),
            UploadLimits(max_image_pixels=399),
        )


def test_rejects_pillow_decompression_bomb_as_upload_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "recipe.jpg"
    path.write_bytes(b"not-empty")
    monkeypatch.setattr(
        "app.services.upload_policy.Image.open",
        lambda _path: (_ for _ in ()).throw(Image.DecompressionBombError("bomb")),
    )

    with pytest.raises(UploadRejected, match="corrupt"):
        validate_download(path, UploadMetadata("recipe.jpg", "image/jpeg"))


def test_rejects_pixel_excess_before_image_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "recipe.jpg"
    path.write_bytes(b"header")

    class OversizedImage:
        format = "JPEG"
        size = (21, 20)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def verify(self) -> None:
            raise AssertionError("verify must not run after the pixel limit is exceeded")

    monkeypatch.setattr("app.services.upload_policy.Image.open", lambda _path: OversizedImage())

    with pytest.raises(UploadRejected, match="pixel"):
        validate_download(
            path,
            UploadMetadata("recipe.jpg", "image/jpeg"),
            UploadLimits(max_image_pixels=399),
        )


def test_rejects_pdf_over_page_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "recipe.pdf"
    path.write_bytes(b"%PDF-1.7\n")
    monkeypatch.setattr(
        "app.services.upload_policy.pdfinfo_from_path",
        lambda _path, **_kwargs: {"Pages": 4, "Page size": "612 x 792 pts"},
    )

    with pytest.raises(UploadRejected, match="pages"):
        validate_download(
            path,
            UploadMetadata("recipe.pdf", "application/pdf"),
            UploadLimits(max_pdf_pages=3),
        )


def test_rejects_pdf_when_page_pixel_geometry_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "recipe.pdf"
    path.write_bytes(b"%PDF-1.7\n")
    monkeypatch.setattr(
        "app.services.upload_policy.pdfinfo_from_path",
        lambda _path, **_kwargs: {"Pages": 1},
    )

    with pytest.raises(UploadRejected, match="pixel"):
        validate_download(path, UploadMetadata("recipe.pdf", "application/pdf"))


def test_rejects_oversized_later_pdf_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "recipe.pdf"
    path.write_bytes(b"%PDF-1.7\n")

    def pdfinfo(_path: Path, **kwargs):
        if kwargs.get("first_page") == 2:
            return {"Pages": 2, "Page    2 size": "1000 x 1000 pts"}
        return {"Pages": 2, "Page size": "100 x 100 pts"}

    monkeypatch.setattr("app.services.upload_policy.pdfinfo_from_path", pdfinfo)

    with pytest.raises(UploadRejected, match="pixel"):
        validate_download(
            path,
            UploadMetadata("recipe.pdf", "application/pdf"),
            UploadLimits(max_image_pixels=1_000_000, pdf_dpi=150),
        )


def test_pdf_inspection_receives_remaining_operation_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "recipe.pdf"
    path.write_bytes(b"%PDF-1.7\n")
    received: list[float] = []

    def pdfinfo(_path: Path, **kwargs):
        received.append(kwargs["timeout"])
        if kwargs.get("first_page") == 2:
            return {"Pages": 2, "Page 2 size": "100 x 100 pts"}
        return {"Pages": 2, "Page size": "100 x 100 pts"}

    monkeypatch.setattr("app.services.upload_policy.pdfinfo_from_path", pdfinfo)
    deadline = time.monotonic() + 1.0

    validate_download(
        path,
        UploadMetadata("recipe.pdf", "application/pdf"),
        deadline=deadline,
    )

    assert len(received) == 2
    assert all(0 < timeout <= 1.0 for timeout in received)


def test_pdf_inspection_timeout_is_a_controlled_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "recipe.pdf"
    path.write_bytes(b"%PDF-1.7\n")

    def timed_out(_path: Path, **kwargs):
        assert 0 < kwargs["timeout"] <= 0.21
        raise PDFPopplerTimeoutError("late")

    monkeypatch.setattr("app.services.upload_policy.pdfinfo_from_path", timed_out)

    with pytest.raises(UploadRejected, match="deadline"):
        validate_download(
            path,
            UploadMetadata("recipe.pdf", "application/pdf"),
            deadline=time.monotonic() + 0.2,
        )


def test_pdf_pixel_estimation_rounds_up_conservatively() -> None:
    from app.services.upload_policy import _estimated_pdf_pixels

    assert _estimated_pdf_pixels("72.1 x 72.1 pts", 72) == 73 * 73


@pytest.mark.asyncio
@pytest.mark.parametrize("declared_size", [None, 1])
async def test_download_aborts_before_overflow_and_removes_quarantine_file(
    tmp_path: Path,
    declared_size: int | None,
) -> None:
    writes: list[int] = []

    class Bot:
        async def get_file(self, _file_id: str):
            return SimpleNamespace(file_path="remote/file")

        async def download_file(self, _path: str, destination, **_kwargs) -> None:
            for chunk in (b"123456", b"abcdef", b"must-not-be-read"):
                writes.append(len(chunk))
                destination.write(chunk)

    document = SimpleNamespace(
        file_name="recipe.pdf",
        mime_type="application/pdf",
        file_size=declared_size,
        file_id="id",
    )
    message = SimpleNamespace(document=document, photo=None, bot=Bot())
    storage = FileStorage(tmp_path, max_size_bytes=10)

    with pytest.raises(UploadRejected, match="size"):
        await storage.save_from_message(message)

    assert writes == [6, 6]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("name", "mime", "content"),
    [
        ("broken.jpg", "image/jpeg", b"not an image"),
        ("broken.pdf", "application/pdf", b"not a pdf"),
    ],
)
def test_corrupt_upload_is_rejected_safely(
    tmp_path: Path, name: str, mime: str, content: bytes
) -> None:
    path = tmp_path / name
    path.write_bytes(content)

    with pytest.raises(UploadRejected):
        validate_download(path, UploadMetadata(name, mime))


def test_file_storage_exposes_complete_document_metadata() -> None:
    document = type(
        "Document",
        (),
        {"file_name": "recipe.pdf", "mime_type": "application/pdf", "file_size": 42},
    )()
    message = type("Message", (), {"document": document, "photo": None})()

    assert FileStorage.metadata_from_message(message) == UploadMetadata(
        "recipe.pdf", "application/pdf", 42
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("OCR_MAX_WORKERS", 0),
        ("OCR_TIMEOUT_SECONDS", 0),
        ("MAX_PDF_PAGES", 0),
        ("MAX_IMAGE_PIXELS", 0),
        ("MAX_OCR_CHARS", 0),
        ("OCR_PDF_DPI", 0),
    ],
)
def test_resource_limits_fail_fast(field: str, value: int) -> None:
    values = {
        "BOT_TOKEN": "token",
        "OWNER_TELEGRAM_USER_ID": 1,
        "ALLOWED_TELEGRAM_USER_IDS": "1",
        field: value,
    }

    with pytest.raises(ValidationError):
        Settings(**values)
