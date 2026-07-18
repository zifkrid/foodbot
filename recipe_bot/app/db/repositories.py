from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.db.models import Category, Family, Recipe, User


DEFAULT_CATEGORIES = [
    ("breakfast", "Завтраки", "#завтрак"),
    ("lunch", "Обеды", "#обед"),
    ("dinner", "Ужины", "#ужин"),
]


class FamilyRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_or_create_default_family(self) -> Family:
        result = await self.session.scalar(select(Family).where(Family.title == settings.default_family_title))
        if result:
            return result
        family = Family(title=settings.default_family_title)
        self.session.add(family)
        await self.session.flush()
        return family


class UserRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_or_create_allowed_user(self, telegram_user_id: int, full_name: str | None) -> User:
        user = await self.session.scalar(select(User).where(User.telegram_user_id == telegram_user_id))
        if user:
            return user
        family = await FamilyRepository(self.session).get_or_create_default_family()
        user = User(telegram_user_id=telegram_user_id, full_name=full_name, family_id=family.id)
        self.session.add(user)
        await self.session.flush()
        return user


class CategoryRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def ensure_defaults(self) -> None:
        for slug, title, hashtag in DEFAULT_CATEGORIES:
            exists = await self.session.scalar(select(Category).where(Category.slug == slug))
            if not exists:
                self.session.add(Category(slug=slug, title=title, hashtag=hashtag))
        await self.session.flush()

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


class RecipeRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def next_number(self, family_id: int, category_id: int) -> int:
        current = await self.session.scalar(
            select(func.max(Recipe.number_in_category)).where(
                Recipe.family_id == family_id, Recipe.category_id == category_id
            )
        )
        return int(current or 0) + 1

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
