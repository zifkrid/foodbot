import asyncio
import importlib.util
import re
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import Base, Category, Family, Recipe, User


@pytest.mark.asyncio
async def test_concurrent_double_save_returns_one_recipe_identity(
    tmp_path: Path,
) -> None:
    service_spec = importlib.util.find_spec("app.services.draft_service")
    assert service_spec is not None, "draft service is not implemented"

    from app.db.models import DraftStatus, RecipeDraft
    from app.services.draft_service import DraftNotFoundError, DraftService

    database_path = tmp_path / "draft-race.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{database_path.as_posix()}",
        connect_args={"timeout": 30},
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions() as session:
            family = Family(title="Synthetic family")
            session.add(family)
            await session.flush()
            user = User(telegram_user_id=1001, family_id=family.id)
            category = Category(
                slug="synthetic",
                title="Synthetic",
                hashtag="#synthetic",
            )
            session.add_all([user, category])
            await session.flush()
            draft = await DraftService(session).create_draft(
                family_id=family.id,
                user_id=user.id,
                payload={
                    "category_id": category.id,
                    "parsed_recipe": {
                        "title": "Concurrent recipe",
                        "ingredients": [],
                        "steps": ["Cook"],
                    },
                    "source_file_path": "synthetic.jpg",
                    "ocr_text": "synthetic OCR",
                },
            )
            draft_id = draft.id
            assert re.fullmatch(r"[A-Za-z0-9_-]{22}", draft_id)
            family_id = family.id
            user_id = user.id
            await session.commit()

        async with sessions() as session:
            with pytest.raises(DraftNotFoundError):
                await DraftService(session).save_draft(
                    draft_id=draft_id,
                    family_id=family_id + 1,
                    user_id=user_id,
                )
            await session.rollback()
            with pytest.raises(DraftNotFoundError):
                await DraftService(session).save_draft(
                    draft_id=draft_id,
                    family_id=family_id,
                    user_id=user_id + 1,
                )
            await session.rollback()
            assert await session.scalar(select(func.count(Recipe.id))) == 0

        start = asyncio.Event()

        async def save_once() -> int:
            async with sessions() as session:
                await start.wait()
                recipe = await DraftService(session).save_draft(
                    draft_id=draft_id,
                    family_id=family_id,
                    user_id=user_id,
                )
                await session.commit()
                return recipe.id

        tasks = [asyncio.create_task(save_once()) for _ in range(2)]
        start.set()
        recipe_ids = await asyncio.gather(*tasks)

        assert recipe_ids[0] == recipe_ids[1]
        async with sessions() as session:
            assert await session.scalar(select(func.count(Recipe.id))) == 1
            stored_draft = await session.scalar(
                select(RecipeDraft).where(
                    RecipeDraft.id == draft_id,
                    RecipeDraft.family_id == family_id,
                    RecipeDraft.user_id == user_id,
                )
            )
            assert stored_draft is not None
            assert stored_draft.status is DraftStatus.SAVED
            assert stored_draft.saved_recipe_id == recipe_ids[0]
    finally:
        await engine.dispose()
