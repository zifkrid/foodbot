import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram.types import CallbackQuery, Message, TelegramObject
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import settings
from app.db.models import User
from app.db.repositories import (
    CategoryRepository,
    ConcurrentWriteError,
    DatabaseWriteError,
    UserRepository,
    map_database_write_error,
)


AUTH_WRITE_ATTEMPTS = 3


class AuthService:
    def __init__(self, session_maker: async_sessionmaker):
        self.session_maker = session_maker

    async def provision_allowed_user(
        self,
        telegram_user_id: int,
        full_name: str | None,
    ) -> User:
        for attempt in range(AUTH_WRITE_ATTEMPTS):
            try:
                async with self.session_maker.begin() as session:
                    user = await UserRepository(session).get_or_create_allowed_user(
                        telegram_user_id,
                        full_name,
                    )
                    await CategoryRepository(session).ensure_defaults()
                    return user
            except (IntegrityError, OperationalError) as error:
                conflict = map_database_write_error(error)
            except ConcurrentWriteError as error:
                conflict = error
            except DatabaseWriteError:
                raise
            if isinstance(conflict, DatabaseWriteError):
                raise conflict
            if attempt + 1 == AUTH_WRITE_ATTEMPTS:
                raise conflict
            await asyncio.sleep(0.05 * (attempt + 1))
        raise ConcurrentWriteError("Database is busy; please retry the operation.")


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

        db_user = await AuthService(self.session_maker).provision_allowed_user(
            user.id,
            user.full_name,
        )

        data["family_id"] = db_user.family_id
        data["db_user_id"] = db_user.id
        return await handler(event, data)

    def _reply_target(self, event: TelegramObject) -> Message | None:
        if isinstance(event, Message):
            return event
        if isinstance(event, CallbackQuery):
            return event.message if isinstance(event.message, Message) else None
        return None
