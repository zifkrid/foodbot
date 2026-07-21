from pathlib import Path

import pytesseract
from pdf2image import convert_from_path, pdfinfo_from_path
from PIL import Image

from app.services.ocr_executor import OCRUnavailable
from app.services.upload_policy import UploadRejected


class OCRService:
    def __init__(self, *, pdf_dpi: int = 150, max_chars: int = 50_000):
        self.pdf_dpi = pdf_dpi
        self.max_chars = max_chars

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
        except (OCRUnavailable, UploadRejected):
            raise
        except Exception as exc:
            raise OCRUnavailable("OCR tool could not process the file.") from exc

    def _extract_text(self, path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            pages = self._render_pdf_pages(path)
            parts = []
            for index, page in enumerate(pages, start=1):
                text = pytesseract.image_to_string(page, lang="rus+eng").strip()
                if text:
                    parts.append(f"--- Страница {index} ---\n{text}")
            return "\n\n".join(parts).strip()
        with Image.open(path) as image:
            return pytesseract.image_to_string(image, lang="rus+eng").strip()

    def _render_pdf_pages(self, path: Path):
        page_count = int(pdfinfo_from_path(path)["Pages"])
        for index in range(1, page_count + 1):
            rendered = convert_from_path(
                path,
                dpi=self.pdf_dpi,
                first_page=index,
                last_page=index,
            )
            if len(rendered) != 1:
                raise OCRUnavailable("PDF renderer returned an invalid page.")
            page = rendered[0]
            try:
                yield page
            finally:
                page.close()
