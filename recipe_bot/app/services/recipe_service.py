import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category, Ingredient, Recipe, Step, User
from app.db.repositories import (
    CategoryRepository,
    RecipeRepository,
    commit_write,
    stable_write,
)
from app.schemas.recipe import ParsedIngredient, ParsedRecipe
from app.services.category_vocabulary import category_slug
from app.services.ingredient_normalizer import IngredientNormalizer


HASHTAGS = {"#завтрак", "#обед", "#ужин"}
INVALID_CATEGORY_MESSAGE = "Категория должна быть: завтрак, обед или ужин."


class FamilyMismatchError(ValueError):
    """The requested family does not own the supplied user."""


class RecipeService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self._categories = CategoryRepository(session)
        self._recipes = RecipeRepository(session)

    async def category_from_caption(self, caption: str):
        tags = {tag.lower() for tag in re.findall(r"#\w+", caption)}
        matched = tags & HASHTAGS
        if not matched:
            return None
        return await self._categories.by_hashtag(sorted(matched)[0])

    async def list_categories(self):
        return await self._categories.list()

    async def category_by_id(self, category_id: int):
        return await self._categories.by_id(category_id)

    async def list_recipes(self, family_id: int, category_id: int):
        return await self._recipes.list_by_category(family_id, category_id)

    async def plan_categories(self, family_id: int) -> tuple[list[Category], list[str]]:
        categories = await self._categories.list()
        counts = await self._recipes.counts_by_categories(
            family_id,
            {category.id for category in categories},
        )
        warnings = [
            f"{category.title}: пока нет рецептов"
            for category in categories
            if counts.get(category.id, 0) == 0
        ]
        return categories, warnings

    @stable_write
    async def create_recipe(
        self,
        family_id: int,
        created_by_user_id: int,
        category,
        parsed_recipe: ParsedRecipe,
        source_file_path: str,
        ocr_text: str,
    ) -> Recipe:
        creator_id = await self.session.scalar(
            select(User.id).where(
                User.id == created_by_user_id,
                User.family_id == family_id,
            )
        )
        if creator_id is None:
            raise FamilyMismatchError("Recipe creator does not belong to this family.")
        recipe = await self._recipes.create_with_next_number(
            family_id=family_id,
            created_by_user_id=created_by_user_id,
            category_id=category.id,
            title=parsed_recipe.title,
            source_file_path=source_file_path,
            ocr_text=ocr_text,
        )
        for index, ingredient in enumerate(parsed_recipe.ingredients, start=1):
            self.session.add(
                Ingredient(
                    recipe_id=recipe.id,
                    position=index,
                    raw_text=ingredient.raw_text,
                    name=ingredient.name,
                    normalized_name=ingredient.normalized_name,
                    amount=ingredient.amount,
                    unit=ingredient.unit,
                )
            )
        for index, step in enumerate(parsed_recipe.steps, start=1):
            self.session.add(Step(recipe_id=recipe.id, position=index, text=step))
        await self.session.flush()
        recipe.category = category
        return recipe

    async def get_recipe(self, family_id: int, recipe_id: int) -> Recipe | None:
        return await self._recipes.by_id(family_id, recipe_id)

    def format_parsed_recipe_draft(self, category: Category, parsed_recipe: ParsedRecipe) -> str:
        ingredients = "\n".join(f"- {item.raw_text}" for item in parsed_recipe.ingredients)
        if not ingredients:
            ingredients = "- ингредиенты не распознаны"
        steps = "\n".join(f"{index}. {step}" for index, step in enumerate(parsed_recipe.steps, start=1))
        if not steps:
            steps = "1. шаги приготовления не распознаны"
        return (
            "Черновик рецепта. Проверьте перед сохранением.\n\n"
            f"Категория: {category.title}\n"
            f"Предложенное название: {parsed_recipe.title}\n\n"
            f"Ингредиенты:\n{ingredients}\n\n"
            f"Шаги приготовления:\n{steps}"
        )

    def parsed_recipe_from_data(self, data: dict) -> ParsedRecipe:
        return ParsedRecipe.model_validate(data)

    def parsed_recipe_to_data(self, parsed_recipe: ParsedRecipe) -> dict:
        return parsed_recipe.model_dump()

    def replace_title(self, parsed_recipe: ParsedRecipe, title: str) -> ParsedRecipe:
        parsed_recipe.title = title.strip()[:255] or parsed_recipe.title
        return parsed_recipe

    def replace_ingredients_from_text(self, parsed_recipe: ParsedRecipe, text: str) -> ParsedRecipe:
        parsed_recipe.ingredients = self.parse_ingredient_lines(text)
        return parsed_recipe

    def replace_steps_from_text(self, parsed_recipe: ParsedRecipe, text: str) -> ParsedRecipe:
        parsed_recipe.steps = self.parse_step_lines(text)
        return parsed_recipe

    def parse_ingredient_lines(self, text: str) -> list[ParsedIngredient]:
        normalizer = IngredientNormalizer()
        lines = [line.strip(" -•\t") for line in text.splitlines()]
        return [normalizer.parse(line) for line in lines if line]

    def parse_step_lines(self, text: str) -> list[str]:
        steps = []
        for line in text.splitlines():
            line = re.sub(r"^\s*\d+[\).:-]?\s*", "", line).strip(" -•\t")
            if line:
                steps.append(line)
        return steps

    @stable_write
    async def update_recipe_title(self, family_id: int, recipe_id: int, title: str) -> Recipe | None:
        recipe = await self._recipes.by_id(family_id, recipe_id)
        if recipe is None:
            return None
        recipe.title = title.strip()[:255] or recipe.title
        await self.session.flush()
        await commit_write(self.session)
        return recipe

    @stable_write
    async def update_recipe_ingredients(self, family_id: int, recipe_id: int, text: str) -> Recipe | None:
        recipe = await self._recipes.by_id(family_id, recipe_id)
        if recipe is None:
            return None
        for ingredient in list(recipe.ingredients):
            await self.session.delete(ingredient)
        recipe.ingredients.clear()
        await self.session.flush()
        for index, ingredient in enumerate(self.parse_ingredient_lines(text), start=1):
            recipe.ingredients.append(
                Ingredient(
                    recipe_id=recipe.id,
                    position=index,
                    raw_text=ingredient.raw_text,
                    name=ingredient.name,
                    normalized_name=ingredient.normalized_name,
                    amount=ingredient.amount,
                    unit=ingredient.unit,
                )
            )
        await self.session.flush()
        recipe = await self._recipes.by_id(family_id, recipe_id)
        await commit_write(self.session)
        return recipe

    @stable_write
    async def update_recipe_steps(self, family_id: int, recipe_id: int, text: str) -> Recipe | None:
        recipe = await self._recipes.by_id(family_id, recipe_id)
        if recipe is None:
            return None
        for step in list(recipe.steps):
            await self.session.delete(step)
        recipe.steps.clear()
        await self.session.flush()
        for index, step in enumerate(self.parse_step_lines(text), start=1):
            recipe.steps.append(Step(recipe_id=recipe.id, position=index, text=step))
        await self.session.flush()
        recipe = await self._recipes.by_id(family_id, recipe_id)
        await commit_write(self.session)
        return recipe

    async def recipes_for_plan(self, family_id: int, plan: dict[str, list[int]]) -> tuple[list[Recipe], list[str]]:
        categories = await self._categories.by_slugs(set(plan))
        categories_by_slug = {category.slug: category for category in categories}
        counts = await self._recipes.counts_by_categories(family_id, {category.id for category in categories})
        requested = {
            (category.id, number)
            for slug, numbers in plan.items()
            if (category := categories_by_slug.get(slug)) is not None
            for number in numbers
        }
        loaded = await self._recipes.by_category_numbers(family_id, requested)
        recipes_by_number = {(recipe.category_id, recipe.number_in_category): recipe for recipe in loaded}
        found: list[Recipe] = []
        warnings: list[str] = []
        for slug, numbers in plan.items():
            category = categories_by_slug.get(slug)
            if category is None:
                continue
            if counts.get(category.id, 0) == 0:
                warnings.append(f"{category.title}: категория пуста")
                continue
            for number in numbers:
                recipe = recipes_by_number.get((category.id, number))
                if recipe is None:
                    warnings.append(f"{category.title} #{number}: рецепт не найден")
                    continue
                found.append(recipe)
        return found, warnings

    async def recipes_by_ids(self, family_id: int, recipe_ids: set[int]) -> list[Recipe]:
        recipes = await self._recipes.by_ids(family_id, recipe_ids)
        recipes_by_id = {recipe.id: recipe for recipe in recipes}
        return [recipes_by_id[recipe_id] for recipe_id in sorted(recipe_ids) if recipe_id in recipes_by_id]

    async def delete_recipe(self, family_id: int, category_word: str, number: int) -> bool:
        return await self.delete_recipe_with_source(family_id, category_word, number) is not None

    async def get_recipe_by_category_number(
        self,
        family_id: int,
        category_word: str,
        number: int,
    ) -> Recipe | None:
        slug = category_slug(category_word)
        if slug is None:
            raise ValueError(INVALID_CATEGORY_MESSAGE)
        category = await self._categories.by_slug(slug)
        if category is None:
            return None
        return await self._recipes.by_category_number(family_id, category.id, number)

    @stable_write
    async def delete_recipe_with_source(
        self,
        family_id: int,
        category_word: str,
        number: int,
    ) -> Recipe | None:
        slug = category_slug(category_word)
        if slug is None:
            raise ValueError(INVALID_CATEGORY_MESSAGE)
        category = await self._categories.by_slug(slug)
        if category is None:
            return None
        recipe = await self._recipes.by_category_number(family_id, category.id, number)
        if recipe is None:
            return None
        await self.session.delete(recipe)
        await commit_write(self.session)
        return recipe

    @stable_write
    async def delete_recipe_by_id(
        self,
        family_id: int,
        recipe_id: int,
    ) -> Recipe | None:
        recipe = await self._recipes.by_id(family_id, recipe_id)
        if recipe is None:
            return None
        await self.session.delete(recipe)
        await commit_write(self.session)
        return recipe
