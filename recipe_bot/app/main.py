from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from pathlib import Path
import time

from app.bot.handlers import delete, edit, planning, recipes, start, upload
from app.config import settings
from app.db.database import init_db, session_maker
from app.healthcheck import supervise_with_heartbeat
from app.observability import OperationalMiddleware, PublicError, report_failure
from app.services.auth_service import AuthMiddleware
from app.utils.process_lock import ProcessLock, ProcessLockError


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    auth_service = AuthMiddleware(session_maker)

    dp.update.outer_middleware(OperationalMiddleware())
    dp.message.middleware(auth_service.middleware)
    dp.callback_query.middleware(auth_service.middleware)
    dp.include_router(start.router)
    dp.include_router(upload.router)
    dp.include_router(recipes.router)
    dp.include_router(edit.router)
    dp.include_router(planning.router)
    dp.include_router(delete.router)
    return dp


async def main() -> None:
    await init_db()
    bot = Bot(token=settings.bot_token)
    dp = build_dispatcher()

    await supervise_with_heartbeat(
        dp.start_polling(bot),
        settings.heartbeat_path,
        settings.heartbeat_interval_seconds,
    )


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

    started_at = time.monotonic()
    try:
        run()
    except ProcessLockError as exc:
        error = PublicError(
            "process_lock_unavailable",
            "Бот уже запущен или временно недоступен.",
            True,
        )
        print(
            report_failure(error, operation="failure", started_at=started_at, exc=exc),
            file=sys.stderr,
        )
        raise SystemExit(1) from exc
