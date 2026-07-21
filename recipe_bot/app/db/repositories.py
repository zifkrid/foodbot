from __future__ import annotations

import builtins
from contextlib import asynccontextmanager
from functools import wraps
from typing import Any

from sqlalchemy import func, select, tuple_
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.db.models import Category, Family, Recipe, User


DEFAULT_CATEGORIES = [
    ("breakfast", "Завтраки", "#завтрак"),
    ("lunch", "Обеды", "#обед"),
    ("dinner", "Ужины", "#ужин"),
]


class ConcurrentWriteError(RuntimeError):
    """A stable boundary error for exhausted SQLite write contention."""


class DatabaseWriteError(RuntimeError):
    """A stable boundary error for non-contention database write failures."""


def is_sqlite_write_contention(error: OperationalError) -> bool:
    original = error.orig
    sqlite_error_code = getattr(original, "sqlite_errorcode", None)
    if sqlite_error_code in {5, 6}:
        return True
    message = str(original).lower()
    return any(
        marker in message
        for marker in (
            "database is locked",
            "database table is locked",
            "database schema is locked",
            "database is busy",
        )
    )


def map_database_write_error(
    error: IntegrityError | OperationalError,
) -> ConcurrentWriteError | DatabaseWriteError:
    if isinstance(error, OperationalError) and is_sqlite_write_contention(error):
        return ConcurrentWriteError("Database is busy; please retry the operation.")
    return DatabaseWriteError("Database write failed.")


@asynccontextmanager
async def stable_write_boundary(session: AsyncSession):
    try:
        yield
    except (IntegrityError, OperationalError) as error:
        await session.rollback()
        raise map_database_write_error(error) from error


def stable_write(method):
    @wraps(method)
    async def wrapped(self, *args: Any, **kwargs: Any):
        async with stable_write_boundary(self.session):
            return await method(self, *args, **kwargs)

    return wrapped


async def commit_write(session: AsyncSession) -> None:
    try:
        await session.commit()
    except (IntegrityError, OperationalError) as error:
        await session.rollback()
        raise map_database_write_error(error) from error


class FamilyRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_or_create_default_family(self) -> Family:
        await self.session.execute(
            sqlite_insert(Family)
            .values(title=settings.default_family_title)
            .on_conflict_do_nothing(index_elements=[Family.title])
        )
        family = await self.session.scalar(
            select(Family).where(
                Family.title == settings.default_family_title
            )
        )
        if family is None:
            raise DatabaseWriteError("Database write failed.")
        return family


class UserRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_or_create_allowed_user(self, telegram_user_id: int, full_name: str | None) -> User:
        family = await FamilyRepository(self.session).get_or_create_default_family()
        await self.session.execute(
            sqlite_insert(User)
            .values(
                telegram_user_id=telegram_user_id,
                full_name=full_name,
                family_id=family.id,
            )
            .on_conflict_do_nothing(index_elements=[User.telegram_user_id])
        )
        user = await self.session.scalar(
            select(User).where(User.telegram_user_id == telegram_user_id)
        )
        if user is None:
            raise DatabaseWriteError("Database write failed.")
        return user


class CategoryRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def ensure_defaults(self) -> None:
        existing = set(
            await self.session.scalars(
                select(Category.slug).where(
                    Category.slug.in_(slug for slug, _, _ in DEFAULT_CATEGORIES)
                )
            )
        )
        if len(existing) == len(DEFAULT_CATEGORIES):
            return
        for slug, title, hashtag in DEFAULT_CATEGORIES:
            if slug in existing:
                continue
            await self.session.execute(
                sqlite_insert(Category)
                .values(slug=slug, title=title, hashtag=hashtag)
                .on_conflict_do_nothing(index_elements=[Category.slug])
            )

    async def by_hashtag(self, hashtag: str) -> Category | None:
        await self.ensure_defaults()
        return await self.session.scalar(select(Category).where(Category.hashtag == hashtag))

    async def by_slug(self, slug: str) -> Category | None:
        await self.ensure_defaults()
        return await self.session.scalar(select(Category).where(Category.slug == slug))

    async def by_id(self, category_id: int) -> Category | None:
        await self.ensure_defaults()
        return await self.session.scalar(select(Category).where(Category.id == category_id))

    async def list(self) -> list[Category]:
        await self.ensure_defaults()
        result = await self.session.scalars(select(Category).order_by(Category.id))
        return list(result)

    async def by_slugs(self, slugs: set[str]) -> builtins.list[Category]:
        if not slugs:
            return []
        await self.ensure_defaults()
        result = await self.session.scalars(
            select(Category).where(Category.slug.in_(slugs)).order_by(Category.id)
        )
        return list(result)


class RecipeRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create_with_next_number(
        self,
        *,
        family_id: int,
        created_by_user_id: int,
        category_id: int,
        title: str,
        source_file_path: str,
        ocr_text: str,
    ) -> Recipe:
        next_number = (
            select(func.coalesce(func.max(Recipe.number_in_category), 0) + 1)
            .where(
                Recipe.family_id == family_id,
                Recipe.category_id == category_id,
            )
            .scalar_subquery()
        )
        statement = (
            sqlite_insert(Recipe)
            .values(
                family_id=family_id,
                created_by_user_id=created_by_user_id,
                category_id=category_id,
                number_in_category=next_number,
                title=title,
                source_file_path=source_file_path,
                ocr_text=ocr_text,
            )
            .returning(Recipe)
        )
        result = await self.session.execute(statement)
        return result.scalar_one()

    async def list_by_category(self, family_id: int, category_id: int) -> list[Recipe]:
        result = await self.session.scalars(
            select(Recipe)
            .where(Recipe.family_id == family_id, Recipe.category_id == category_id)
            .order_by(Recipe.number_in_category)
        )
        return list(result)

    async def by_id(self, family_id: int, recipe_id: int) -> Recipe | None:
        return await self.session.scalar(
            select(Recipe)
            .where(Recipe.family_id == family_id, Recipe.id == recipe_id)
            .options(selectinload(Recipe.category), selectinload(Recipe.ingredients), selectinload(Recipe.steps))
        )

    async def by_category_number(self, family_id: int, category_id: int, number: int) -> Recipe | None:
        return await self.session.scalar(
            select(Recipe)
            .where(
                Recipe.family_id == family_id,
                Recipe.category_id == category_id,
                Recipe.number_in_category == number,
            )
            .options(selectinload(Recipe.ingredients), selectinload(Recipe.steps), selectinload(Recipe.category))
        )

    async def by_ids(self, family_id: int, recipe_ids: set[int]) -> list[Recipe]:
        if not recipe_ids:
            return []
        result = await self.session.scalars(
            select(Recipe)
            .where(Recipe.family_id == family_id, Recipe.id.in_(recipe_ids))
            .order_by(Recipe.id)
            .options(
                selectinload(Recipe.category),
                selectinload(Recipe.ingredients),
                selectinload(Recipe.steps),
            )
        )
        return list(result)

    async def by_category_numbers(
        self,
        family_id: int,
        category_numbers: set[tuple[int, int]],
    ) -> list[Recipe]:
        if not category_numbers:
            return []
        result = await self.session.scalars(
            select(Recipe)
            .where(
                Recipe.family_id == family_id,
                tuple_(Recipe.category_id, Recipe.number_in_category).in_(category_numbers),
            )
            .options(
                selectinload(Recipe.category),
                selectinload(Recipe.ingredients),
                selectinload(Recipe.steps),
            )
        )
        return list(result)

    async def counts_by_categories(self, family_id: int, category_ids: set[int]) -> dict[int, int]:
        if not category_ids:
            return {}
        rows = await self.session.execute(
            select(Recipe.category_id, func.count(Recipe.id))
            .where(Recipe.family_id == family_id, Recipe.category_id.in_(category_ids))
            .group_by(Recipe.category_id)
        )
        return {category_id: count for category_id, count in rows}
