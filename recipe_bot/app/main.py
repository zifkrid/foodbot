from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from pathlib import Path

from app.bot.handlers import delete, edit, planning, recipes, start, upload
from app.config import settings
from app.db.database import init_db, session_maker
from app.services.auth_service import AuthMiddleware
from app.utils.process_lock import ProcessLock, ProcessLockError


async def main() -> None:
    await init_db()
    bot = Bot(token=settings.bot_token)
    dp = Dispatcher(storage=MemoryStorage())
    auth_service = AuthMiddleware(session_maker)

    dp.message.middleware(auth_service.middleware)
    dp.callback_query.middleware(auth_service.middleware)
    dp.include_router(start.router)
    dp.include_router(upload.router)
    dp.include_router(recipes.router)
    dp.include_router(edit.router)
    dp.include_router(planning.router)
    dp.include_router(delete.router)

    await dp.start_polling(bot)


def run(lock_path: Path = Path("data/bot.lock")) -> None:
    import asyncio

    lock = ProcessLock(lock_path)
    lock.acquire()
    try:
        asyncio.run(main())
    finally:
        lock.release()


if __name__ == "__main__":
    import sys

    try:
        run()
    except ProcessLockError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1) from exc
