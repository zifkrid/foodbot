from pathlib import Path

import pytesseract
from pdf2image import convert_from_path
from PIL import Image


class OCRService:
    def extract_texts(self, paths: list[Path]) -> str:
        parts = []
        for index, path in enumerate(paths, start=1):
            text = self.extract_text(path)
            if text:
                parts.append(f"--- Страница {index} ---\n{text}")
        return "\n\n".join(parts).strip()

    def extract_text(self, path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            pages = convert_from_path(path)
            parts = []
            for index, page in enumerate(pages, start=1):
                text = pytesseract.image_to_string(page, lang="rus+eng").strip()
                if text:
                    parts.append(f"--- Страница {index} ---\n{text}")
            return "\n\n".join(parts).strip()
        with Image.open(path) as image:
            return pytesseract.image_to_string(image, lang="rus+eng").strip()
