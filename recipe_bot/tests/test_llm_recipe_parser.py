from types import SimpleNamespace

import openai
import pytest

from app.services.llm_recipe_parser import LLMIngredient, LLMRecipe, LLMRecipeParser


class FakeResponses:
    def __init__(self, output_parsed) -> None:
        self.output_parsed = output_parsed
        self.calls = []

    async def parse(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(output_parsed=self.output_parsed)


class FakeClient:
    def __init__(self, output_parsed) -> None:
        self.responses = FakeResponses(output_parsed)


@pytest.mark.asyncio
async def test_parser_accepts_injected_openai_compatible_client() -> None:
    client = FakeClient(
        LLMRecipe(
            title="Сырники",
            ingredients=[LLMIngredient(raw_text="творог 500 г", name="творог", amount=500, unit="г")],
            steps=["Смешать"],
        )
    )
    parser = LLMRecipeParser(client=client, model="proxy-model")

    result = await parser.parse("OCR text")

    assert result.title == "Сырники"
    assert result.ingredients[0].normalized_name == "творог"
    assert client.responses.calls[0]["model"] == "proxy-model"


@pytest.mark.asyncio
async def test_parser_rejects_empty_structured_response() -> None:
    parser = LLMRecipeParser(client=FakeClient(None), model="proxy-model")

    with pytest.raises(ValueError, match="parsed recipe"):
        await parser.parse("OCR text")


def test_parser_constructs_client_with_proxy_url_and_timeout(monkeypatch) -> None:
    captured = {}

    def fake_openai(**kwargs):
        captured.update(kwargs)
        return FakeClient(None)

    monkeypatch.setattr(openai, "AsyncOpenAI", fake_openai)

    LLMRecipeParser(
        api_key="proxy-key",
        base_url="https://llm-proxy.example/v1",
        timeout_seconds=12,
    )

    assert captured == {
        "api_key": "proxy-key",
        "base_url": "https://llm-proxy.example/v1",
        "timeout": 12,
    }
