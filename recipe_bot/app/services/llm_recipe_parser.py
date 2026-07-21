import asyncio
import time
from collections.abc import Callable
from typing import Any, Protocol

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


class LLMAdapter(Protocol):
    async def parse(self, text: str, deadline: float) -> LLMRecipe: ...


class LLMAdapterError(Exception):
    def __init__(self, *, retryable: bool) -> None:
        super().__init__("LLM adapter failed.")
        self.retryable = retryable


class LLMDeadlineExceeded(LLMAdapterError):
    def __init__(self) -> None:
        super().__init__(retryable=False)


class OpenAIRecipeAdapter:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else settings.openai_api_key
        self.model = model or settings.openai_model
        self.base_url = base_url if base_url is not None else settings.openai_base_url
        self._client_factory = client_factory

    async def parse(self, text: str, deadline: float) -> LLMRecipe:
        if not self.api_key:
            raise LLMAdapterError(retryable=False)

        if self._client_factory is None:
            from openai import AsyncOpenAI

            factory = AsyncOpenAI
        else:
            factory = self._client_factory
        client_kwargs = {"api_key": self.api_key}
        if self.base_url:
            client_kwargs["base_url"] = self.base_url
        client = factory(**client_kwargs)
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LLMDeadlineExceeded()
            try:
                response = await asyncio.wait_for(
                    client.responses.parse(
                        model=self.model,
                        input=[
                            {
                                "role": "system",
                                "content": (
                                    "Extract a cooking recipe from OCR text. Return only the recipe structure. "
                                    "Do not put cooking instructions into ingredients. "
                                    "Ingredients must be food/product items only. "
                                    "Steps must be ordered cooking actions, without numbering prefixes. "
                                    "Normalize units to one of: г, кг, мл, л, шт, ст.л., ч.л., "
                                    "щепотка, по вкусу when possible. If an amount is unknown, use null. "
                                    "If a line is OCR noise, ignore it."
                                ),
                            },
                            {"role": "user", "content": f"OCR text:\n{text}"},
                        ],
                        text_format=LLMRecipe,
                    ),
                    timeout=remaining,
                )
            except TimeoutError as exc:
                raise LLMDeadlineExceeded() from exc
            except Exception as exc:
                if _is_retryable_openai_error(exc):
                    raise LLMAdapterError(retryable=True) from exc
                raise
            parsed = response.output_parsed
            if parsed is None:
                raise LLMAdapterError(retryable=False)
            return parsed
        finally:
            await client.close()


def _is_retryable_openai_error(exc: BaseException) -> bool:
    try:
        from openai import (
            APIConnectionError,
            APITimeoutError,
            InternalServerError,
            RateLimitError,
        )
    except ImportError:
        return False
    return isinstance(
        exc, (APIConnectionError, APITimeoutError, InternalServerError, RateLimitError)
    )


class LLMRecipeParser:
    def __init__(
        self,
        *,
        adapter: LLMAdapter | None = None,
        timeout_seconds: float | None = None,
        max_input_chars: int | None = None,
        max_attempts: int | None = None,
    ) -> None:
        self.normalizer = IngredientNormalizer()
        self.adapter = adapter or OpenAIRecipeAdapter()
        self.timeout_seconds = (
            settings.llm_timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        self.max_input_chars = (
            settings.llm_max_input_chars if max_input_chars is None else max_input_chars
        )
        self.max_attempts = (
            settings.llm_max_attempts if max_attempts is None else max_attempts
        )
        if self.timeout_seconds <= 0 or self.max_input_chars <= 0 or self.max_attempts <= 0:
            raise ValueError("LLM policy limits must be positive.")

    async def parse(self, ocr_text: str) -> ParsedRecipe:
        bounded_text = ocr_text[: self.max_input_chars]
        deadline = time.monotonic() + self.timeout_seconds
        parsed: LLMRecipe | None = None
        for attempt in range(self.max_attempts):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LLMDeadlineExceeded()
            try:
                parsed = await asyncio.wait_for(
                    self.adapter.parse(bounded_text, deadline), timeout=remaining
                )
                break
            except TimeoutError as exc:
                raise LLMDeadlineExceeded() from exc
            except LLMAdapterError as exc:
                if not exc.retryable or attempt + 1 >= self.max_attempts:
                    raise
                if time.monotonic() >= deadline:
                    raise LLMDeadlineExceeded() from exc
        if parsed is None:
            raise LLMAdapterError(retryable=False)
        return self._to_parsed_recipe(parsed)

    def _to_parsed_recipe(self, parsed: LLMRecipe) -> ParsedRecipe:
        ingredients = []
        for item in parsed.ingredients:
            raw_text = item.raw_text or self._format_raw_ingredient(
                item.name, item.amount, item.unit
            )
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

        return ParsedRecipe(
            title=parsed.title.strip()[:255],
            ingredients=ingredients,
            steps=parsed.steps,
        )

    def _format_raw_ingredient(
        self, name: str, amount: float | None, unit: str | None
    ) -> str:
        parts = [name]
        if amount is not None:
            parts.append(str(amount))
        if unit:
            parts.append(unit)
        return " ".join(parts)
