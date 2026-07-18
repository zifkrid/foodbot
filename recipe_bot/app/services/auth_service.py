from collections.abc import Awaitable, Callable
from typing import Any

from aiogram.types import CallbackQuery, Message, TelegramObject
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import settings
from app.db.repositories import UserRepository


class AuthMiddleware:
    def __init__(self, session_maker: async_sessionmaker):
        self.session_maker = session_maker

    async def middleware(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None:
            return await handler(event, data)
        if user.id not in settings.allowed_telegram_user_ids:
            target = self._reply_target(event)
            if target:
                await target.answer("Доступ запрещен. Обратитесь к владельцу семейной базы рецептов.")
            return None

        async with self.session_maker() as session:
            db_user = await UserRepository(session).get_or_create_allowed_user(user.id, user.full_name)
            await session.commit()

        data["family_id"] = db_user.family_id
        data["db_user_id"] = db_user.id
        return await handler(event, data)

    def _reply_target(self, event: TelegramObject) -> Message | None:
        if isinstance(event, Message):
            return event
        if isinstance(event, CallbackQuery):
            return event.message if isinstance(event.message, Message) else None
        return None
