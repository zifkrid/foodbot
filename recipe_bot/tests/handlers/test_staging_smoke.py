from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.types import TelegramObject
import pytest

from app.bot.handlers.start import start
from app.config import settings
from app.services.auth_service import AuthMiddleware


@pytest.mark.asyncio
async def test_start_smoke_returns_the_main_family_recipe_entrypoint() -> None:
    message = SimpleNamespace(answer=AsyncMock())

    await start(message)

    reply = message.answer.await_args.args[0]
    assert reply.startswith("Доступ разрешен.")
    assert "/recipes" in reply
    assert "/plan" in reply
    assert message.answer.await_args.kwargs["reply_markup"] is not None


@pytest.mark.asyncio
async def test_auth_smoke_denies_an_identity_outside_the_allowlist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    middleware = AuthMiddleware(AsyncMock())
    reply_target = SimpleNamespace(answer=AsyncMock())
    handler = AsyncMock()
    event = TelegramObject()
    monkeypatch.setattr(settings, "allowed_telegram_user_ids", {1, 2})
    monkeypatch.setattr(middleware, "_reply_target", lambda _event: reply_target)

    result = await middleware.middleware(
        handler,
        event,
        {"event_from_user": SimpleNamespace(id=999, full_name="Denied")},
    )

    assert result is None
    handler.assert_not_awaited()
    reply = reply_target.answer.await_args.args[0]
    assert reply.startswith("Доступ запрещен.")
