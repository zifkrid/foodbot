import asyncio
import ast
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# Importing the runtime database module installs the connection policy used by
# independently created application/test engines.
from app.db import database as runtime_database  # noqa: F401
from app.db.models import Base, Category, Family, Recipe, User
from app.db.repositories import (
    CategoryRepository,
    FamilyRepository,
    UserRepository,
)
from app.schemas.recipe import ParsedRecipe
from app.services.recipe_service import RecipeService


def _sessions(database_path: Path) -> tuple:
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{database_path.as_posix()}",
        connect_args={"timeout": 30},
    )
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_handlers_do_not_own_raw_transactions() -> None:
    handlers_root = Path(__file__).resolve().parents[2] / "app" / "bot" / "handlers"
    transaction_calls: list[str] = []
    for handler_path in handlers_root.glob("*.py"):
        tree = ast.parse(handler_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"begin", "commit", "rollback"}
            ):
                transaction_calls.append(
                    f"{handler_path.name}:{node.lineno}:{node.func.attr}"
                )
    assert transaction_calls == []


@pytest.mark.asyncio
async def test_concurrent_recipe_numbers_are_unique_and_contiguous(
    tmp_path: Path,
) -> None:
    engine, sessions = _sessions(tmp_path / "recipe-number-race.db")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            family = Family(title="Concurrent recipes")
            category = Category(
                slug="concurrent",
                title="Concurrent",
                hashtag="#concurrent",
            )
            session.add_all([family, category])
            await session.flush()
            user = User(telegram_user_id=7001, family_id=family.id)
            session.add(user)
            await session.commit()
            family_id = family.id
            category_id = category.id
            user_id = user.id

        start = asyncio.Event()

        async def create_one(index: int) -> int:
            async with sessions() as session:
                await start.wait()
                category = await session.get(Category, category_id)
                assert category is not None
                recipe = await RecipeService(session).create_recipe(
                    family_id=family_id,
                    created_by_user_id=user_id,
                    category=category,
                    parsed_recipe=ParsedRecipe(
                        title=f"Recipe {index}",
                        ingredients=[],
                        steps=["Cook"],
                    ),
                    source_file_path=f"{index}.jpg",
                    ocr_text=f"OCR {index}",
                )
                await session.commit()
                return recipe.number_in_category

        tasks = [asyncio.create_task(create_one(index)) for index in range(12)]
        start.set()
        numbers = await asyncio.gather(*tasks)

        assert sorted(numbers) == list(range(1, 13))
        async with sessions() as session:
            stored = await session.scalars(
                select(Recipe.number_in_category)
                .where(
                    Recipe.family_id == family_id,
                    Recipe.category_id == category_id,
                )
                .order_by(Recipe.number_in_category)
            )
            assert list(stored) == list(range(1, 13))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_default_family_user_and_category_provisioning(
    tmp_path: Path,
) -> None:
    engine, sessions = _sessions(tmp_path / "provisioning-race.db")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        start = asyncio.Event()

        async def provision(index: int) -> tuple[int, int]:
            async with sessions() as session:
                await start.wait()
                family = await FamilyRepository(session).get_or_create_default_family()
                user = await UserRepository(session).get_or_create_allowed_user(
                    telegram_user_id=8000 + index,
                    full_name=f"User {index}",
                )
                await CategoryRepository(session).ensure_defaults()
                await session.commit()
                return family.id, user.family_id

        tasks = [asyncio.create_task(provision(index)) for index in range(12)]
        start.set()
        identities = await asyncio.gather(*tasks)

        family_ids = {family_id for identity in identities for family_id in identity}
        assert len(family_ids) == 1
        async with sessions() as session:
            assert await session.scalar(select(func.count(Family.id))) == 1
            assert await session.scalar(select(func.count(User.id))) == 12
            assert await session.scalar(select(func.count(Category.id))) == 3
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_exhausted_sqlite_busy_wait_is_a_stable_domain_error(
    tmp_path: Path,
) -> None:
    from app.db.repositories import ConcurrentWriteError

    engine, sessions = _sessions(tmp_path / "busy-domain-error.db")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            family = Family(title="Busy family")
            category = Category(slug="busy", title="Busy", hashtag="#busy")
            session.add_all([family, category])
            await session.flush()
            user = User(telegram_user_id=9001, family_id=family.id)
            session.add(user)
            await session.commit()
            family_id = family.id
            category_id = category.id
            user_id = user.id

        async with sessions() as blocker:
            await blocker.execute(text("PRAGMA busy_timeout=10"))
            await blocker.execute(
                text("UPDATE families SET title = title WHERE id = :family_id"),
                {"family_id": family_id},
            )
            async with sessions() as contender:
                await contender.execute(text("PRAGMA busy_timeout=10"))
                category = await contender.get(Category, category_id)
                assert category is not None
                with pytest.raises(
                    ConcurrentWriteError,
                    match="Database is busy; please retry the operation.",
                ):
                    await RecipeService(contender).create_recipe(
                        family_id=family_id,
                        created_by_user_id=user_id,
                        category=category,
                        parsed_recipe=ParsedRecipe(
                            title="Contended",
                            ingredients=[],
                            steps=[],
                        ),
                        source_file_path="busy.jpg",
                        ocr_text="busy",
                    )
    finally:
        await engine.dispose()
