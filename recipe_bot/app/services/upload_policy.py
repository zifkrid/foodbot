from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from pathlib import Path

from pdf2image import pdfinfo_from_path
from pdf2image.exceptions import PDFPopplerTimeoutError
from PIL import Image, UnidentifiedImageError


class UploadRejected(ValueError):
    """The downloaded upload violates a public resource or format limit."""


@dataclass(frozen=True)
class UploadMetadata:
    file_name: str
    mime_type: str | None
    declared_size: int | None = None


@dataclass(frozen=True)
class UploadLimits:
    max_bytes: int = 20 * 1024 * 1024
    max_pdf_pages: int = 12
    max_image_pixels: int = 24_000_000
    pdf_dpi: int = 150

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            if value <= 0:
                raise ValueError(f"{name} must be positive")


@dataclass(frozen=True)
class ValidatedUpload:
    path: Path
    media_type: str
    size_bytes: int
    page_count: int
    max_page_pixels: int


_EXTENSION_TYPES = {
    ".jpg": ("JPEG", "image/jpeg"),
    ".jpeg": ("JPEG", "image/jpeg"),
    ".png": ("PNG", "image/png"),
    ".pdf": ("PDF", "application/pdf"),
}


def validate_download(
    path: Path,
    metadata: UploadMetadata,
    limits: UploadLimits | None = None,
    *,
    deadline: float | None = None,
) -> ValidatedUpload:
    limits = limits or UploadLimits()
    suffix = Path(metadata.file_name).suffix.lower()
    stored_suffix = path.suffix.lower()
    expected = _EXTENSION_TYPES.get(suffix)
    if expected is None or stored_suffix != suffix:
        raise UploadRejected("Unsupported or mismatched extension.")

    expected_format, expected_mime = expected
    if (metadata.mime_type or "").lower() != expected_mime:
        raise UploadRejected("MIME type does not match the file extension.")

    try:
        actual_size = path.stat().st_size
    except OSError as exc:
        raise UploadRejected("Downloaded file is unavailable.") from exc
    if actual_size <= 0 or actual_size > limits.max_bytes:
        raise UploadRejected("Actual file size exceeds the upload limit.")

    if expected_format == "PDF":
        operation_deadline = deadline if deadline is not None else time.monotonic() + 30.0
        return _validate_pdf(path, limits, actual_size, operation_deadline)
    return _validate_image(path, expected_format, expected_mime, limits, actual_size)


def _validate_image(
    path: Path,
    expected_format: str,
    expected_mime: str,
    limits: UploadLimits,
    actual_size: int,
) -> ValidatedUpload:
    try:
        with Image.open(path) as image:
            actual_format = (image.format or "").upper()
            width, height = image.size
            pixels = width * height
            if pixels <= 0 or pixels > limits.max_image_pixels:
                raise UploadRejected("Image pixel limit exceeded.")
            image.verify()
    except UploadRejected:
        raise
    except (Image.DecompressionBombError, OSError, ValueError, UnidentifiedImageError) as exc:
        raise UploadRejected("Downloaded image is corrupt.") from exc
    if actual_format != expected_format:
        raise UploadRejected("File content does not match its extension.")
    return ValidatedUpload(path, expected_mime, actual_size, 1, pixels)


def _validate_pdf(
    path: Path,
    limits: UploadLimits,
    actual_size: int,
    deadline: float,
) -> ValidatedUpload:
    try:
        with path.open("rb") as file:
            if not file.read(5).startswith(b"%PDF-"):
                raise UploadRejected("Downloaded PDF is corrupt.")
        info = pdfinfo_from_path(path, timeout=_remaining_timeout(deadline))
        pages = int(info["Pages"])
    except UploadRejected:
        raise
    except PDFPopplerTimeoutError as exc:
        raise UploadRejected("Upload operation deadline expired during PDF inspection.") from exc
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise UploadRejected("Downloaded PDF is corrupt.") from exc
    except Exception as exc:
        raise UploadRejected("Downloaded PDF cannot be inspected.") from exc
    if pages <= 0 or pages > limits.max_pdf_pages:
        raise UploadRejected("PDF pages limit exceeded.")

    try:
        max_pixels = _max_pdf_page_pixels(path, info, pages, limits.pdf_dpi, deadline)
    except UploadRejected:
        raise
    except PDFPopplerTimeoutError as exc:
        raise UploadRejected("Upload operation deadline expired during PDF inspection.") from exc
    except Exception as exc:
        raise UploadRejected("PDF page pixel geometry cannot be inspected.") from exc
    if max_pixels <= 0 or max_pixels > limits.max_image_pixels:
        raise UploadRejected("PDF page pixel limit exceeded.")
    return ValidatedUpload(path, "application/pdf", actual_size, pages, max_pixels)


def _estimated_pdf_pixels(page_size: object, dpi: int) -> int:
    if not isinstance(page_size, str):
        return 0
    match = re.search(r"([0-9.]+)\s+x\s+([0-9.]+)\s+pts", page_size)
    if match is None:
        return 0
    try:
        width_points, height_points = (float(value) for value in match.groups())
        return math.ceil(width_points * dpi / 72) * math.ceil(height_points * dpi / 72)
    except (OverflowError, ValueError):
        return 0


def _max_pdf_page_pixels(
    path: Path,
    info: dict,
    pages: int,
    dpi: int,
    deadline: float,
) -> int:
    max_pixels = _estimated_pdf_pixels(_page_size(info), dpi)
    for page in range(2, pages + 1):
        page_info = pdfinfo_from_path(
            path,
            first_page=page,
            last_page=page,
            timeout=_remaining_timeout(deadline),
        )
        max_pixels = max(max_pixels, _estimated_pdf_pixels(_page_size(page_info), dpi))
    return max_pixels


def _remaining_timeout(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise UploadRejected("Upload operation deadline expired during PDF inspection.")
    return remaining


def _page_size(info: dict) -> object:
    if "Page size" in info:
        return info["Page size"]
    return next(
        (value for key, value in info.items() if re.fullmatch(r"Page\s+\d+\s+size", key)),
        None,
    )
