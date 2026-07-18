from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db import database as runtime_database  # noqa: F401
from app.db.models import Base, Category, Family, User
from app.db.repositories import (
    ConcurrentWriteError,
    UserRepository,
    map_database_write_error,
)
from app.schemas.recipe import ParsedRecipe
from app.services.auth_service import AuthService
from app.services.draft_service import DraftService
from app.services.recipe_service import RecipeService


def _sessions(database_path: Path) -> tuple:
    engine = create_async_engine(f"sqlite+aiosqlite:///{database_path.as_posix()}")
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_non_contention_operational_error_maps_to_distinct_stable_error() -> None:
    error = OperationalError("INSERT", {}, Exception("disk I/O error"))

    mapped = map_database_write_error(error)

    assert type(mapped).__name__ == "DatabaseWriteError"
    assert not isinstance(mapped, (IntegrityError, OperationalError))


@pytest.mark.parametrize(
    "message",
    ["database is locked", "database table is locked", "database is busy"],
)
def test_only_sqlite_contention_operational_errors_map_to_concurrent(
    message: str,
) -> None:
    mapped = map_database_write_error(
        OperationalError("INSERT", {}, Exception(message))
    )

    assert isinstance(mapped, ConcurrentWriteError)


@pytest.mark.asyncio
async def test_recipe_create_rejects_creator_from_another_family(
    tmp_path: Path,
) -> None:
    engine, sessions = _sessions(tmp_path / "recipe-family-mismatch.db")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            family_a = Family(title="Family A")
            family_b = Family(title="Family B")
            category = Category(slug="family", title="Family", hashtag="#family")
            session.add_all([family_a, family_b, category])
            await session.flush()
            user_b = User(telegram_user_id=3002, family_id=family_b.id)
            session.add(user_b)
            await session.commit()

            with pytest.raises(ValueError, match="family"):
                await RecipeService(session).create_recipe(
                    family_id=family_a.id,
                    created_by_user_id=user_b.id,
                    category=category,
                    parsed_recipe=ParsedRecipe(
                        title="Wrong family",
                        ingredients=[],
                        steps=[],
                    ),
                    source_file_path="wrong.jpg",
                    ocr_text="wrong",
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_draft_create_rejects_owner_from_another_family(
    tmp_path: Path,
) -> None:
    engine, sessions = _sessions(tmp_path / "draft-family-mismatch.db")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            family_a = Family(title="Draft Family A")
            family_b = Family(title="Draft Family B")
            session.add_all([family_a, family_b])
            await session.flush()
            user_b = User(telegram_user_id=4002, family_id=family_b.id)
            session.add(user_b)
            await session.commit()

            with pytest.raises(ValueError, match="family"):
                await DraftService(session).create_draft(
                    family_id=family_a.id,
                    user_id=user_b.id,
                    payload={"source_file_path": "wrong.jpg"},
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_draft_flush_integrity_failure_is_stable_and_session_recovers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, sessions = _sessions(tmp_path / "draft-flush-recovery.db")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            family = Family(title="Flush recovery")
            session.add(family)
            await session.flush()
            user = User(telegram_user_id=4501, family_id=family.id)
            session.add(user)
            await session.commit()
            original_flush = session.flush
            flush = AsyncMock(
                side_effect=IntegrityError("INSERT", {}, Exception("constraint failed"))
            )
            monkeypatch.setattr(session, "flush", flush)

            with pytest.raises(RuntimeError) as caught:
                await DraftService(session).create_draft(
                    family_id=family.id,
                    user_id=user.id,
                    payload={"source_file_path": "invalid.jpg"},
                )

            assert type(caught.value).__name__ == "DatabaseWriteError"
            monkeypatch.setattr(session, "flush", original_flush)
            assert await session.scalar(select(func.count(Family.id))) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_recipe_execute_operational_failure_rolls_back_and_is_stable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, sessions = _sessions(tmp_path / "recipe-execute-recovery.db")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            family = Family(title="Execute recovery")
            category = Category(slug="execute", title="Execute", hashtag="#execute")
            session.add_all([family, category])
            await session.flush()
            user = User(telegram_user_id=5001, family_id=family.id)
            session.add(user)
            await session.commit()

            original_execute = session.execute
            original_rollback = session.rollback
            execute = AsyncMock(
                side_effect=OperationalError("INSERT", {}, Exception("disk I/O error"))
            )
            rollback = AsyncMock(wraps=original_rollback)
            monkeypatch.setattr(session, "execute", execute)
            monkeypatch.setattr(session, "rollback", rollback)

            with pytest.raises(RuntimeError) as caught:
                await RecipeService(session).create_recipe(
                    family_id=family.id,
                    created_by_user_id=user.id,
                    category=category,
                    parsed_recipe=ParsedRecipe(title="Failure", ingredients=[], steps=[]),
                    source_file_path="failure.jpg",
                    ocr_text="failure",
                )

            assert type(caught.value).__name__ == "DatabaseWriteError"
            rollback.assert_awaited_once()
            monkeypatch.setattr(session, "execute", original_execute)
            assert await session.scalar(select(func.count(Family.id))) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_auth_nonbusy_operational_error_is_not_retried(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, sessions = _sessions(tmp_path / "auth-nonbusy.db")
    calls = 0

    async def fail_once(self, telegram_user_id: int, full_name: str | None):
        nonlocal calls
        calls += 1
        raise OperationalError("INSERT", {}, Exception("disk I/O error"))

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        monkeypatch.setattr(UserRepository, "get_or_create_allowed_user", fail_once)

        with pytest.raises(RuntimeError) as caught:
            await AuthService(sessions).provision_allowed_user(6001, "Failure")

        assert type(caught.value).__name__ == "DatabaseWriteError"
        assert calls == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_auth_retry_rolls_back_failed_attempt_before_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, sessions = _sessions(tmp_path / "auth-retry-rollback.db")
    original = UserRepository.get_or_create_allowed_user
    calls = 0

    async def fail_busy_once(self, telegram_user_id: int, full_name: str | None):
        nonlocal calls
        calls += 1
        if calls == 1:
            self.session.add(Family(title="Rolled back attempt"))
            await self.session.flush()
            raise OperationalError("INSERT", {}, Exception("database is locked"))
        return await original(self, telegram_user_id, full_name)

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        monkeypatch.setattr(
            UserRepository,
            "get_or_create_allowed_user",
            fail_busy_once,
        )

        user = await AuthService(sessions).provision_allowed_user(7001, "Retry")

        assert calls == 2
        async with sessions() as session:
            assert user.id is not None
            assert await session.scalar(
                select(func.count(Family.id)).where(Family.title == "Rolled back attempt")
            ) == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_auth_exhausted_busy_retries_raise_stable_concurrent_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, sessions = _sessions(tmp_path / "auth-exhausted-busy.db")
    calls = 0

    async def always_busy(self, telegram_user_id: int, full_name: str | None):
        nonlocal calls
        calls += 1
        raise OperationalError("INSERT", {}, Exception("database is locked"))

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        monkeypatch.setattr(UserRepository, "get_or_create_allowed_user", always_busy)

        with pytest.raises(
            ConcurrentWriteError,
            match="Database is busy; please retry the operation.",
        ):
            await AuthService(sessions).provision_allowed_user(8001, "Busy")

        assert calls == 3
    finally:
        await engine.dispose()
