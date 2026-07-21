import time
from pathlib import Path

import pytest
from PIL import Image

from app.services.ocr_executor import OCRUnavailable
from app.services.ocr_service import OCRService
from app.services.upload_policy import UploadRejected


def test_pdf_is_rendered_one_page_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    rendered: list[tuple[int, int, int]] = []

    monkeypatch.setattr(
        "app.services.ocr_service.pdfinfo_from_path",
        lambda _path, **_kwargs: {"Pages": 3},
    )

    def render(_path: Path, *, dpi: int, first_page: int, last_page: int, **_kwargs):
        rendered.append((first_page, last_page, dpi))
        return [Image.new("RGB", (4, 4), color="white")]

    monkeypatch.setattr("app.services.ocr_service.convert_from_path", render)
    monkeypatch.setattr(
        "app.services.ocr_service.pytesseract.image_to_string",
        lambda _image, **_kwargs: "text",
    )

    result = OCRService(pdf_dpi=144, max_chars=100).extract_text(Path("recipe.pdf"))

    assert rendered == [(1, 1, 144), (2, 2, 144), (3, 3, 144)]
    assert result.count("text") == 3


def test_native_ocr_tools_receive_remaining_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    native_timeouts: list[float] = []
    monkeypatch.setattr(
        "app.services.ocr_service.pdfinfo_from_path",
        lambda _path, **kwargs: native_timeouts.append(kwargs["timeout"]) or {"Pages": 1},
    )

    def render(_path: Path, **kwargs):
        native_timeouts.append(kwargs["timeout"])
        return [Image.new("RGB", (4, 4), color="white")]

    monkeypatch.setattr("app.services.ocr_service.convert_from_path", render)

    def recognize(_image, **kwargs):
        native_timeouts.append(kwargs["timeout"])
        return "text"

    monkeypatch.setattr("app.services.ocr_service.pytesseract.image_to_string", recognize)

    result = OCRService(
        pdf_dpi=144,
        max_chars=100,
        deadline=time.monotonic() + 1.0,
    ).extract_text(Path("recipe.pdf"))

    assert result.endswith("text")
    assert len(native_timeouts) == 3
    assert all(0 < timeout <= 1.0 for timeout in native_timeouts)


def test_ocr_service_rejects_text_over_character_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "recipe.jpg"
    Image.new("RGB", (4, 4)).save(path)
    monkeypatch.setattr(
        "app.services.ocr_service.pytesseract.image_to_string",
        lambda _image, **_kwargs: "x" * 11,
    )

    with pytest.raises(UploadRejected, match="character"):
        OCRService(max_chars=10).extract_text(path)


def test_pdf_ocr_stops_as_soon_as_character_limit_is_exceeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rendered: list[int] = []
    monkeypatch.setattr(
        "app.services.ocr_service.pdfinfo_from_path",
        lambda _path, **_kwargs: {"Pages": 3},
    )

    def render(_path: Path, *, first_page: int, **_kwargs):
        rendered.append(first_page)
        return [Image.new("RGB", (4, 4), color="white")]

    monkeypatch.setattr("app.services.ocr_service.convert_from_path", render)
    monkeypatch.setattr(
        "app.services.ocr_service.pytesseract.image_to_string",
        lambda _image, **_kwargs: "x" * 11,
    )

    with pytest.raises(UploadRejected, match="character"):
        OCRService(max_chars=10).extract_text(Path("recipe.pdf"))

    assert rendered == [1]


def test_ocr_service_rejects_combined_text_over_character_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = OCRService(max_chars=10)
    monkeypatch.setattr(service, "extract_text", lambda _path: "123456")

    with pytest.raises(UploadRejected, match="character"):
        service.extract_texts([Path("one.jpg"), Path("two.jpg")])


@pytest.mark.parametrize("suffix", [".jpg", ".pdf"])
@pytest.mark.ocr_tools
def test_corrupt_media_becomes_controlled_ocr_error(tmp_path: Path, suffix: str) -> None:
    path = tmp_path / f"broken{suffix}"
    path.write_bytes(b"broken")

    with pytest.raises(OCRUnavailable):
        OCRService().extract_text(path)
