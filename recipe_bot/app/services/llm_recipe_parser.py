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
    def __init__(self) -> None:
        self.normalizer = IngredientNormalizer()

    async def parse(self, ocr_text: str) -> ParsedRecipe:
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY is empty.")

        from openai import AsyncOpenAI

        client_kwargs = {"api_key": settings.openai_api_key}
        if settings.openai_base_url:
            client_kwargs["base_url"] = settings.openai_base_url
        client = AsyncOpenAI(**client_kwargs)
        response = await client.responses.parse(
            model=settings.openai_model,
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
