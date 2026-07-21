from pathlib import Path

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import Base, Category, Family, Ingredient, Recipe, Step, User
from app.db.repositories import DEFAULT_CATEGORIES
from app.services.recipe_service import RecipeService


@pytest.mark.asyncio
async def test_plan_batch_queries_are_bounded_and_family_isolated(tmp_path: Path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'batch.db').as_posix()}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    statements: list[str] = []

    def count_statement(*args: object) -> None:
        statements.append(str(args[2]))

    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            family = Family(title="Batch family")
            other_family = Family(title="Other family")
            breakfast = Category(slug="breakfast", title="Завтраки", hashtag="#завтрак")
            lunch = Category(slug="lunch", title="Обеды", hashtag="#обед")
            dinner = Category(slug="dinner", title="Ужины", hashtag="#ужин")
            session.add_all([family, other_family, breakfast, lunch, dinner])
            await session.flush()
            owner = User(telegram_user_id=100, family_id=family.id)
            outsider = User(telegram_user_id=200, family_id=other_family.id)
            session.add_all([owner, outsider])
            await session.flush()
            recipes = [
                Recipe(
                    family_id=family.id,
                    category_id=breakfast.id,
                    created_by_user_id=owner.id,
                    number_in_category=number,
                    title=f"Breakfast {number}",
                    source_file_path="test.jpg",
                    ocr_text="test",
                )
                for number in range(1, 7)
            ]
            foreign = Recipe(
                family_id=other_family.id,
                category_id=breakfast.id,
                created_by_user_id=outsider.id,
                number_in_category=1,
                title="Foreign",
                source_file_path="foreign.jpg",
                ocr_text="foreign",
            )
            session.add_all([*recipes, foreign])
            await session.flush()
            for recipe in recipes:
                session.add(Ingredient(recipe_id=recipe.id, position=1, raw_text="Мука", name="мука", normalized_name="мука"))
                session.add(Step(recipe_id=recipe.id, position=1, text="Смешать"))
            await session.commit()

            event.listen(engine.sync_engine, "before_cursor_execute", count_statement)
            found, warnings = await RecipeService(session).recipes_for_plan(
                family.id,
                {"breakfast": [6, 2, 99], "lunch": [1]},
            )
            event.remove(engine.sync_engine, "before_cursor_execute", count_statement)

            assert [recipe.title for recipe in found] == ["Breakfast 6", "Breakfast 2"]
            assert all(recipe.family_id == family.id for recipe in found)
            assert [item.raw_text for item in found[0].ingredients] == ["Мука"]
            assert [step.text for step in found[0].steps] == ["Смешать"]
            assert warnings == ["Завтраки #99: рецепт не найден", "Обеды: категория пуста"]
            assert len(statements) == 7
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_recipe_id_batch_statement_count_does_not_grow_per_selection(tmp_path: Path) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'ids.db').as_posix()}")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            family = Family(title="IDs family")
            category = Category(slug="breakfast", title="Завтраки", hashtag="#завтрак")
            session.add_all([family, category])
            await session.flush()
            owner = User(telegram_user_id=300, family_id=family.id)
            session.add(owner)
            await session.flush()
            recipes = [
                Recipe(
                    family_id=family.id,
                    category_id=category.id,
                    created_by_user_id=owner.id,
                    number_in_category=number,
                    title=str(number),
                    source_file_path="test.jpg",
                    ocr_text="test",
                )
                for number in range(1, 7)
            ]
            session.add_all(recipes)
            await session.commit()

            async def statement_count(ids: set[int]) -> int:
                count = 0

                def increment(*args: object) -> None:
                    nonlocal count
                    count += 1

                event.listen(engine.sync_engine, "before_cursor_execute", increment)
                try:
                    await RecipeService(session).recipes_by_ids(family.id, ids)
                finally:
                    event.remove(engine.sync_engine, "before_cursor_execute", increment)
                return count

            one = await statement_count({recipes[0].id})
            six = await statement_count({recipe.id for recipe in recipes})

            assert six == one == 4
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_plan_category_query_count_does_not_grow_with_category_count(tmp_path: Path) -> None:
    async def measure(extra_categories: int) -> tuple[int, int]:
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{(tmp_path / f'categories-{extra_categories}.db').as_posix()}"
        )
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        statements = 0

        def increment(*args: object) -> None:
            nonlocal statements
            statements += 1

        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions() as session:
                family = Family(title=f"Category family {extra_categories}")
                categories = [
                    Category(slug=slug, title=title, hashtag=hashtag)
                    for slug, title, hashtag in DEFAULT_CATEGORIES
                ]
                categories.extend(
                    Category(
                        slug=f"custom-{index}",
                        title=f"Custom {index}",
                        hashtag=f"#custom-{index}",
                    )
                    for index in range(extra_categories)
                )
                session.add_all([family, *categories])
                await session.commit()

                event.listen(engine.sync_engine, "before_cursor_execute", increment)
                try:
                    loaded, warnings = await RecipeService(session).plan_categories(family.id)
                finally:
                    event.remove(engine.sync_engine, "before_cursor_execute", increment)

                assert len(loaded) == len(categories)
                assert len(warnings) == len(categories)
                return statements, len(loaded)
        finally:
            await engine.dispose()

    few_statements, few_categories = await measure(1)
    many_statements, many_categories = await measure(8)

    assert many_categories > few_categories
    assert few_statements == many_statements == 3
