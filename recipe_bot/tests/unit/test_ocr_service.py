from pathlib import Path

from app.services.ocr_service import OCRService


def test_extract_texts_combines_multiple_files(monkeypatch) -> None:
    service = OCRService()
    texts = {
        Path("page1.jpg"): "Ингредиенты\nМука 100 г",
        Path("page2.jpg"): "Шаги\nСмешать.",
    }

    monkeypatch.setattr(service, "extract_text", lambda path: texts[path])

    assert service.extract_texts([Path("page1.jpg"), Path("page2.jpg")]) == (
        "--- Страница 1 ---\nИнгредиенты\nМука 100 г\n\n"
        "--- Страница 2 ---\nШаги\nСмешать."
    )
