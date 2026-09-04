import importlib
import importlib.util

import pytest

from app.schemas.recipe import ParsedRecipe


def load_hybrid_module():
    assert importlib.util.find_spec("app.services.hybrid_recipe_parser") is not None
    return importlib.import_module("app.services.hybrid_recipe_parser")


class LocalParser:
    def parse(self, text: str) -> ParsedRecipe:
        return ParsedRecipe(title="Local", ingredients=[], steps=[text])


class LLMParser:
    def __init__(self, result: ParsedRecipe | Exception) -> None:
        self.result = result

    async def parse(self, text: str) -> ParsedRecipe:
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.mark.asyncio
async def test_hybrid_parser_uses_llm_result_when_enabled() -> None:
    hybrid_recipe_parser = load_hybrid_module()
    service = hybrid_recipe_parser.HybridRecipeParser(
        local=LocalParser(),
        llm=LLMParser(ParsedRecipe(title="LLM", ingredients=[], steps=[])),
        enabled=True,
    )

    outcome = await service.parse("ocr")

    assert outcome.recipe.title == "LLM"
    assert outcome.warning is None


@pytest.mark.asyncio
async def test_hybrid_parser_falls_back_when_intermediary_fails() -> None:
    hybrid_recipe_parser = load_hybrid_module()
    service = hybrid_recipe_parser.HybridRecipeParser(
        local=LocalParser(),
        llm=LLMParser(TimeoutError("proxy timeout")),
        enabled=True,
    )

    outcome = await service.parse("ocr")

    assert outcome.recipe.title == "Local"
    assert outcome.warning is not None
    assert "proxy timeout" in outcome.warning


@pytest.mark.asyncio
async def test_hybrid_parser_skips_llm_when_disabled() -> None:
    hybrid_recipe_parser = load_hybrid_module()
    service = hybrid_recipe_parser.HybridRecipeParser(
        local=LocalParser(),
        llm=LLMParser(AssertionError("must not be called")),
        enabled=False,
    )

    outcome = await service.parse("ocr")

    assert outcome.recipe.title == "Local"
    assert outcome.warning is None
