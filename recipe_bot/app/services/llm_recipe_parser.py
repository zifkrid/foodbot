from typing import Any

from pydantic import BaseModel, Field

from app.config import settings
from app.schemas.recipe import ParsedIngredient, ParsedRecipe
from app.services.ingredient_normalizer import IngredientNormalizer
from app.utils.text import normalize_name
from app.utils.units import normalize_unit


class LLMIngredient(BaseModel):
    raw_text: str = Field(description="Ingredient line as it appears or should appear in the recipe.")
    name: str = Field(description="Ingredient name without amount and unit.")
    amount: float | None = Field(description="Numeric amount. Use null if not specified.")
    unit: str | None = Field(description="Unit: г, кг, мл, л, шт, ст.л., ч.л. or null.")


class LLMRecipe(BaseModel):
    title: str
    ingredients: list[LLMIngredient]
    steps: list[str]


class LLMRecipeParser:
    def __init__(
        self,
        client: Any | None = None,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self.normalizer = IngredientNormalizer()
        self.model = model or settings.openai_model

        if client is not None:
            self.client = client
            return

        resolved_api_key = api_key if api_key is not None else settings.openai_api_key
        if not resolved_api_key:
            self.client = None
            return

        from openai import AsyncOpenAI

        client_kwargs: dict[str, Any] = {
            "api_key": resolved_api_key,
            "timeout": timeout_seconds or settings.openai_timeout_seconds,
        }
        resolved_base_url = base_url if base_url is not None else settings.openai_base_url
        if resolved_base_url:
            client_kwargs["base_url"] = resolved_base_url
        self.client = AsyncOpenAI(**client_kwargs)

    async def parse(self, ocr_text: str) -> ParsedRecipe:
        if self.client is None:
            raise ValueError("OPENAI_API_KEY is empty.")
        response = await self.client.responses.parse(
            model=self.model,
            input=[
                {
                    "role": "system",
                    "content": (
                        "Extract a cooking recipe from OCR text. Return only the recipe structure. "
                        "Do not put cooking instructions into ingredients. "
                        "Ingredients must be food/product items only. "
                        "Steps must be ordered cooking actions, without numbering prefixes. "
                        "Normalize units to one of: г, кг, мл, л, шт, ст.л., ч.л., щепотка, по вкусу when possible. "
                        "If an amount is unknown, use null. If a line is OCR noise, ignore it."
                    ),
                },
                {"role": "user", "content": f"OCR text:\n{ocr_text}"},
            ],
            text_format=LLMRecipe,
        )
        parsed = response.output_parsed
        if parsed is None:
            raise ValueError("LLM did not return a parsed recipe.")

        ingredients = []
        for item in parsed.ingredients:
            raw_text = item.raw_text or self._format_raw_ingredient(item.name, item.amount, item.unit)
            normalized = self.normalizer.parse(raw_text)
            normalized_name = normalize_name(item.name or normalized.name or raw_text)
            ingredients.append(
                ParsedIngredient(
                    raw_text=raw_text,
                    name=item.name or normalized.name,
                    normalized_name=normalized_name,
                    amount=item.amount if item.amount is not None else normalized.amount,
                    unit=normalize_unit(item.unit) or normalized.unit,
                )
            )

        return ParsedRecipe(title=parsed.title.strip()[:255], ingredients=ingredients, steps=parsed.steps)

    def _format_raw_ingredient(self, name: str, amount: float | None, unit: str | None) -> str:
        parts = [name]
        if amount is not None:
            parts.append(str(amount))
        if unit:
            parts.append(unit)
        return " ".join(parts)
