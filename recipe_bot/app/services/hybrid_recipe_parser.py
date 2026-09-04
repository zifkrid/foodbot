from dataclasses import dataclass
from typing import Protocol

from app.schemas.recipe import ParsedRecipe


class LocalRecipeParser(Protocol):
    def parse(self, text: str) -> ParsedRecipe: ...


class AsyncRecipeParser(Protocol):
    async def parse(self, text: str) -> ParsedRecipe: ...


@dataclass(frozen=True)
class ParseOutcome:
    recipe: ParsedRecipe
    warning: str | None = None


class HybridRecipeParser:
    def __init__(self, local: LocalRecipeParser, llm: AsyncRecipeParser, enabled: bool) -> None:
        self.local = local
        self.llm = llm
        self.enabled = enabled

    async def parse(self, text: str) -> ParseOutcome:
        if not self.enabled:
            return ParseOutcome(recipe=self.local.parse(text))

        try:
            return ParseOutcome(recipe=await self.llm.parse(text))
        except Exception as exc:
            return ParseOutcome(
                recipe=self.local.parse(text),
                warning=f"LLM-парсер недоступен, использован локальный парсер: {exc}",
            )
