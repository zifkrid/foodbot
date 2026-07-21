import time
from pathlib import Path

import pytesseract
from pdf2image import convert_from_path, pdfinfo_from_path
from pdf2image.exceptions import PDFPopplerTimeoutError
from PIL import Image

from app.services.ocr_executor import OCRTimeout, OCRUnavailable
from app.services.upload_policy import UploadRejected


class OCRService:
    def __init__(
        self,
        *,
        pdf_dpi: int = 150,
        max_chars: int = 50_000,
        deadline: float | None = None,
    ):
        self.pdf_dpi = pdf_dpi
        self.max_chars = max_chars
        self.deadline = deadline if deadline is not None else time.monotonic() + 30.0

    def extract_texts(self, paths: list[Path]) -> str:
        parts = []
        character_count = 0
        for index, path in enumerate(paths, start=1):
            text = self.extract_text(path)
            character_count += len(text)
            if character_count > self.max_chars:
                raise UploadRejected("OCR character limit exceeded.")
            if text:
                parts.append(f"--- Страница {index} ---\n{text}")
        return "\n\n".join(parts).strip()

    def extract_text(self, path: Path) -> str:
        try:
            text = self._extract_text(path)
            if len(text) > self.max_chars:
                raise UploadRejected("OCR character limit exceeded.")
            return text
        except (OCRTimeout, OCRUnavailable, UploadRejected):
            raise
        except PDFPopplerTimeoutError as exc:
            raise OCRTimeout("OCR deadline expired in the PDF tool.") from exc
        except RuntimeError as exc:
            if "timeout" in str(exc).lower():
                raise OCRTimeout("OCR deadline expired in Tesseract.") from exc
            raise OCRUnavailable("OCR tool could not process the file.") from exc
        except Exception as exc:
            raise OCRUnavailable("OCR tool could not process the file.") from exc

    def _extract_text(self, path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            pages = self._render_pdf_pages(path)
            parts = []
            character_count = 0
            for index, page in enumerate(pages, start=1):
                text = pytesseract.image_to_string(
                    page,
                    lang="rus+eng",
                    timeout=self._remaining_timeout(),
                ).strip()
                character_count += len(text)
                if character_count > self.max_chars:
                    raise UploadRejected("OCR character limit exceeded.")
                if text:
                    parts.append(f"--- Страница {index} ---\n{text}")
            return "\n\n".join(parts).strip()
        with Image.open(path) as image:
            return pytesseract.image_to_string(
                image,
                lang="rus+eng",
                timeout=self._remaining_timeout(),
            ).strip()

    def _render_pdf_pages(self, path: Path):
        page_count = int(
            pdfinfo_from_path(path, timeout=self._remaining_timeout())["Pages"]
        )
        for index in range(1, page_count + 1):
            rendered = convert_from_path(
                path,
                dpi=self.pdf_dpi,
                first_page=index,
                last_page=index,
                timeout=self._remaining_timeout(),
            )
            if len(rendered) != 1:
                raise OCRUnavailable("PDF renderer returned an invalid page.")
            page = rendered[0]
            try:
                yield page
            finally:
                page.close()

    def _remaining_timeout(self) -> float:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise OCRTimeout("OCR deadline expired.")
        return remaining
