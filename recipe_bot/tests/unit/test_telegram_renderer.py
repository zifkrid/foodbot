from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

def _recipe(*, ingredient: str = "Мука 100 г", step: str = "Смешать") -> SimpleNamespace:
    return SimpleNamespace(
        category=SimpleNamespace(title="Завтраки"),
        number_in_category=3,
        title="Сырники",
        ingredients=[SimpleNamespace(raw_text=ingredient)],
        steps=[SimpleNamespace(text=step)],
    )


def test_recipe_card_preserves_existing_visible_text() -> None:
    from app.services.telegram_renderer import TelegramRenderer

    renderer = TelegramRenderer()

    assert renderer.render_recipe_card(_recipe()) == (
        "Завтраки #3\n"
        "Сырники\n\n"
        "Ингредиенты:\n"
        "- Мука 100 г\n\n"
        "Шаги приготовления:\n"
        "1. Смешать"
    )


def test_exact_telegram_boundary_stays_on_one_page() -> None:
    from app.services.telegram_renderer import TelegramRenderer

    pages = TelegramRenderer().paginate("x" * 4096)

    assert [(page.page_number, page.total_pages, len(page.text)) for page in pages] == [(1, 1, 4096)]
    assert pages[0].content == "x" * 4096


def test_long_text_pages_include_numbering_inside_limit_without_loss() -> None:
    from app.services.telegram_renderer import TelegramRenderer

    source = "A" * 4096 + "\n\n" + "B" * 4096 + "\nlast"

    pages = TelegramRenderer().paginate(source)

    assert len(pages) == 3
    assert all(page.page_number == index for index, page in enumerate(pages, start=1))
    assert all(page.total_pages == 3 for page in pages)
    assert all(len(page.text) <= 4096 for page in pages)
    assert all(page.text.startswith(f"Страница {page.page_number}/3\n\n") for page in pages)
    assert "".join(page.content for page in pages) == source


def test_recipe_pages_hard_split_a_single_oversized_ingredient() -> None:
    from app.services.telegram_renderer import TelegramRenderer

    pages = TelegramRenderer().recipe_pages(_recipe(ingredient="я" * 9000))

    assert len(pages) > 1
    assert all(len(page.text) <= 4096 for page in pages)
    assert "".join(page.content for page in pages) == TelegramRenderer().render_recipe_card(
        _recipe(ingredient="я" * 9000)
    )


@pytest.mark.parametrize(
    "separator_offset,separator",
    [(0, "\n"), (-1, "\n\n")],
)
def test_separator_at_content_boundary_never_exceeds_telegram_limit(
    separator_offset: int,
    separator: str,
) -> None:
    from app.services.telegram_renderer import TelegramRenderer

    capacity = 4096 - len("Страница 2/2\n\n")
    source = "A" * (capacity + separator_offset) + separator + "B" * 100

    pages = TelegramRenderer().paginate(source)

    assert all(len(page.text) <= 4096 for page in pages)
    assert "".join(page.content for page in pages) == source


@pytest.mark.asyncio
async def test_empty_text_produces_no_pages_and_no_delivery_call() -> None:
    from app.services.telegram_renderer import TelegramRenderer, answer_pages, edit_pages

    message = SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock())
    pages = TelegramRenderer().paginate("")

    await edit_pages(message, pages)
    await answer_pages(message, pages)

    assert pages == []
    message.edit_text.assert_not_awaited()
    message.answer.assert_not_awaited()
