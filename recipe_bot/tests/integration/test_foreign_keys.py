from pathlib import Path

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# Importing the runtime database module installs the connection policy used by
# independently created application/test engines.
from app.db import database as runtime_database  # noqa: F401
from app.db.models import Base, Category, Family, Ingredient, Recipe, Step, User


def _sessions(database_path: Path) -> tuple:
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{database_path.as_posix()}",
        connect_args={"timeout": 30},
    )
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_every_sqlite_connection_enables_foreign_keys_and_busy_timeout(
    tmp_path: Path,
) -> None:
    engine, sessions = _sessions(tmp_path / "connection-policy.db")
    try:
        async with sessions() as first, sessions() as second:
            assert await first.scalar(text("PRAGMA foreign_keys")) == 1
            assert await second.scalar(text("PRAGMA foreign_keys")) == 1
            first_timeout = await first.scalar(text("PRAGMA busy_timeout"))
            second_timeout = await second.scalar(text("PRAGMA busy_timeout"))
            assert first_timeout == second_timeout == 5_000
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_orphan_inserts_are_rejected_by_database(
    tmp_path: Path,
) -> None:
    engine, sessions = _sessions(tmp_path / "orphan-rejection.db")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            session.add(
                Ingredient(
                    recipe_id=999_999,
                    position=1,
                    raw_text="orphan",
                    name="orphan",
                    normalized_name="orphan",
                )
            )
            with pytest.raises(IntegrityError):
                await session.flush()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_raw_recipe_delete_cascades_to_ingredients_and_steps(
    tmp_path: Path,
) -> None:
    engine, sessions = _sessions(tmp_path / "recipe-delete-cascade.db")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            family = Family(title="Cascade family")
            category = Category(slug="cascade", title="Cascade", hashtag="#cascade")
            session.add_all([family, category])
            await session.flush()
            user = User(telegram_user_id=9101, family_id=family.id)
            session.add(user)
            await session.flush()
            recipe = Recipe(
                family_id=family.id,
                category_id=category.id,
                created_by_user_id=user.id,
                number_in_category=1,
                title="Cascade recipe",
                source_file_path="cascade.jpg",
                ocr_text="cascade",
            )
            session.add(recipe)
            await session.flush()
            session.add_all(
                [
                    Ingredient(
                        recipe_id=recipe.id,
                        position=1,
                        raw_text="ingredient",
                        name="ingredient",
                        normalized_name="ingredient",
                    ),
                    Step(recipe_id=recipe.id, position=1, text="step"),
                ]
            )
            await session.commit()
            recipe_id = recipe.id

        async with sessions.begin() as session:
            await session.execute(delete(Recipe).where(Recipe.id == recipe_id))

        async with sessions() as session:
            assert await session.scalar(select(func.count(Recipe.id))) == 0
            assert await session.scalar(select(func.count(Ingredient.id))) == 0
            assert await session.scalar(select(func.count(Step.id))) == 0
            assert await session.scalar(text("PRAGMA foreign_key_check")) is None
    finally:
        await engine.dispose()
