import asyncio
import time
from types import SimpleNamespace

import pytest

from app.services.llm_recipe_parser import (
    LLMAdapterError,
    LLMDeadlineExceeded,
    LLMIngredient,
    LLMRecipe,
    LLMRecipeParser,
    OpenAIRecipeAdapter,
)


def _recipe() -> LLMRecipe:
    return LLMRecipe(
        title="  Суп  ",
        ingredients=[
            LLMIngredient(
                raw_text="Вода 1 л",
                name="Вода",
                amount=1,
                unit="л",
            )
        ],
        steps=["Смешать"],
    )


@pytest.mark.asyncio
async def test_parser_caps_input_and_reuses_one_deadline_for_retry() -> None:
    class Adapter:
        def __init__(self) -> None:
            self.calls: list[tuple[str, float]] = []

        async def parse(self, text: str, deadline: float) -> LLMRecipe:
            self.calls.append((text, deadline))
            if len(self.calls) == 1:
                raise LLMAdapterError(retryable=True)
            return _recipe()

    adapter = Adapter()
    parser = LLMRecipeParser(
        adapter=adapter,
        timeout_seconds=5,
        max_input_chars=5,
        max_attempts=2,
    )

    parsed = await parser.parse("123456789")

    assert parsed.title == "Суп"
    assert [call[0] for call in adapter.calls] == ["12345", "12345"]
    assert adapter.calls[0][1] == adapter.calls[1][1]
    assert time.monotonic() < adapter.calls[0][1] <= time.monotonic() + 5


@pytest.mark.asyncio
async def test_parser_does_not_retry_unmarked_adapter_failure() -> None:
    class Adapter:
        calls = 0

        async def parse(self, text: str, deadline: float) -> LLMRecipe:
            self.calls += 1
            raise RuntimeError("external-secret")

    adapter = Adapter()
    parser = LLMRecipeParser(adapter=adapter, max_attempts=2)

    with pytest.raises(RuntimeError, match="external-secret"):
        await parser.parse("recipe")

    assert adapter.calls == 1


@pytest.mark.asyncio
async def test_parser_enforces_one_overall_deadline() -> None:
    class SlowAdapter:
        calls = 0

        async def parse(self, text: str, deadline: float) -> LLMRecipe:
            self.calls += 1
            await asyncio.sleep(1)
            return _recipe()

    adapter = SlowAdapter()
    parser = LLMRecipeParser(adapter=adapter, timeout_seconds=0.01, max_attempts=2)

    with pytest.raises(LLMDeadlineExceeded):
        await parser.parse("recipe")

    assert adapter.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_openai_adapter_closes_owned_client(fail: bool) -> None:
    class Responses:
        async def parse(self, **kwargs):
            if fail:
                raise RuntimeError("provider-secret")
            return SimpleNamespace(output_parsed=_recipe())

    class Client:
        def __init__(self) -> None:
            self.responses = Responses()
            self.closed = False

        async def close(self) -> None:
            self.closed = True

    client = Client()
    adapter = OpenAIRecipeAdapter(
        api_key="token-secret",
        model="test-model",
        client_factory=lambda **_kwargs: client,
    )

    if fail:
        with pytest.raises(RuntimeError, match="provider-secret"):
            await adapter.parse("recipe", time.monotonic() + 1)
    else:
        assert (await adapter.parse("recipe", time.monotonic() + 1)).title.strip() == "Суп"

    assert client.closed is True


def test_llm_policy_defaults_are_bounded() -> None:
    parser = LLMRecipeParser(adapter=SimpleNamespace(parse=None))

    assert parser.timeout_seconds == 30
    assert parser.max_input_chars == 50_000
    assert parser.max_attempts == 2
