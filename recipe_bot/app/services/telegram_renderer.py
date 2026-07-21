from dataclasses import dataclass
from typing import Any

from app.schemas.shopping_list import ShoppingList


TELEGRAM_TEXT_LIMIT = 4096


@dataclass(frozen=True)
class TelegramPage:
    text: str
    content: str
    page_number: int
    total_pages: int


class TelegramRenderer:
    def render_recipe_card(self, recipe: Any) -> str:
        ingredients = "\n".join(f"- {item.raw_text}" for item in recipe.ingredients)
        if not ingredients:
            ingredients = "- ингредиенты не распознаны"
        steps = "\n".join(f"{index}. {step.text}" for index, step in enumerate(recipe.steps, start=1))
        if not steps:
            steps = "1. шаги приготовления не распознаны"
        return (
            f"{recipe.category.title} #{recipe.number_in_category}\n"
            f"{recipe.title}\n\n"
            f"Ингредиенты:\n"
            f"{ingredients}\n\n"
            f"Шаги приготовления:\n"
            f"{steps}"
        )

    def recipe_pages(self, recipe: Any) -> list[TelegramPage]:
        return self.paginate(self.render_recipe_card(recipe))

    def shopping_list_pages(
        self,
        shopping_list: ShoppingList,
        warnings: list[str] | None = None,
    ) -> list[TelegramPage]:
        text = shopping_list.to_text()
        if warnings:
            text += "\n\nПредупреждения:\n" + "\n".join(f"- {warning}" for warning in warnings)
        return self.paginate(text)

    def paginate(self, text: str) -> list[TelegramPage]:
        if not text:
            return []
        if len(text) <= TELEGRAM_TEXT_LIMIT:
            return [TelegramPage(text, text, 1, 1)]

        total_guess = 2
        while True:
            prefix_size = len(self._page_prefix(total_guess, total_guess))
            chunks = self._split_content(text, TELEGRAM_TEXT_LIMIT - prefix_size)
            total = len(chunks)
            if total == total_guess:
                break
            total_guess = total

        return [
            TelegramPage(
                text=self._page_prefix(index, total) + content,
                content=content,
                page_number=index,
                total_pages=total,
            )
            for index, content in enumerate(chunks, start=1)
        ]

    @staticmethod
    def _page_prefix(page_number: int, total_pages: int) -> str:
        return f"Страница {page_number}/{total_pages}\n\n"

    @staticmethod
    def _split_content(text: str, limit: int) -> list[str]:
        chunks: list[str] = []
        start = 0
        while len(text) - start > limit:
            end = start + limit
            split = text.rfind("\n\n", start, end)
            delimiter_size = 2
            if split < start + (limit // 2):
                split = text.rfind("\n", start, end)
                delimiter_size = 1
            if split < start + (limit // 2):
                split = end
                delimiter_size = 0
            cut = split + delimiter_size
            if cut <= start or cut > end:
                cut = end
            chunks.append(text[start:cut])
            start = cut
        chunks.append(text[start:])
        return chunks


async def edit_pages(message: Any, pages: list[TelegramPage], *, reply_markup: Any = None) -> None:
    if not pages:
        return
    await message.edit_text(pages[0].text, reply_markup=reply_markup)
    for page in pages[1:]:
        await message.answer(page.text)


async def answer_pages(message: Any, pages: list[TelegramPage], *, reply_markup: Any = None) -> None:
    if not pages:
        return
    await message.answer(pages[0].text, reply_markup=reply_markup)
    for page in pages[1:]:
        await message.answer(page.text)
