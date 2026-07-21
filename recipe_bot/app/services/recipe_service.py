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
from app.services.ingredient_normalizer import IngredientNormalizer


HASHTAGS = {"#завтрак", "#обед", "#ужин"}
CATEGORY_WORDS = {
    "завтрак": "breakfast",
    "завтраки": "breakfast",
    "обед": "lunch",
    "обеды": "lunch",
    "ужин": "dinner",
    "ужины": "dinner",
}


class FamilyMismatchError(ValueError):
    """The requested family does not own the supplied user."""


class RecipeService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.categories = CategoryRepository(session)
        self.recipes = RecipeRepository(session)

    async def category_from_caption(self, caption: str):
        tags = {tag.lower() for tag in re.findall(r"#\w+", caption)}
        matched = tags & HASHTAGS
        if not matched:
            return None
        return await self.categories.by_hashtag(sorted(matched)[0])

    async def list_categories(self):
        return await self.categories.list()

    async def category_by_id(self, category_id: int):
        return await self.categories.by_id(category_id)

    async def list_recipes(self, family_id: int, category_id: int):
        return await self.recipes.list_by_category(family_id, category_id)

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
        recipe = await self.recipes.create_with_next_number(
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

    async def get_recipe_card(self, family_id: int, recipe_id: int) -> str | None:
        recipe = await self.recipes.by_id(family_id, recipe_id)
        if recipe is None:
            return None
        return self.format_recipe_card(recipe)

    async def get_recipe(self, family_id: int, recipe_id: int) -> Recipe | None:
        return await self.recipes.by_id(family_id, recipe_id)

    def format_recipe_card(self, recipe: Recipe) -> str:
        ingredients = "\n".join(f"- {item.raw_text}" for item in recipe.ingredients)
        if not ingredients:
            ingredients = "- ингредиенты не распознаны"
        steps = "\n".join(f"{index}. {step.text}" for index, step in enumerate(recipe.steps, start=1))
        if not steps:
            steps = "1. шаги приготовления не распознаны"
        return (
            f"{recipe.category.title} #{recipe.number_in_category}\n"
            f"{recipe.title}\n\n"
            f"Ингредиенты:\n"
            f"{ingredients}\n\n"
            f"Шаги приготовления:\n"
            f"{steps}"
        )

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
        recipe = await self.recipes.by_id(family_id, recipe_id)
        if recipe is None:
            return None
        recipe.title = title.strip()[:255] or recipe.title
        await self.session.flush()
        await commit_write(self.session)
        return recipe

    @stable_write
    async def update_recipe_ingredients(self, family_id: int, recipe_id: int, text: str) -> Recipe | None:
        recipe = await self.recipes.by_id(family_id, recipe_id)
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
        recipe = await self.recipes.by_id(family_id, recipe_id)
        await commit_write(self.session)
        return recipe

    @stable_write
    async def update_recipe_steps(self, family_id: int, recipe_id: int, text: str) -> Recipe | None:
        recipe = await self.recipes.by_id(family_id, recipe_id)
        if recipe is None:
            return None
        for step in list(recipe.steps):
            await self.session.delete(step)
        recipe.steps.clear()
        await self.session.flush()
        for index, step in enumerate(self.parse_step_lines(text), start=1):
            recipe.steps.append(Step(recipe_id=recipe.id, position=index, text=step))
        await self.session.flush()
        recipe = await self.recipes.by_id(family_id, recipe_id)
        await commit_write(self.session)
        return recipe

    async def recipes_for_plan(self, family_id: int, plan: dict[str, list[int]]) -> tuple[list[Recipe], list[str]]:
        found: list[Recipe] = []
        warnings: list[str] = []
        for slug, numbers in plan.items():
            category = await self.categories.by_slug(slug)
            if category is None:
                continue
            category_recipes = await self.recipes.list_by_category(family_id, category.id)
            if not category_recipes:
                warnings.append(f"{category.title}: категория пуста")
                continue
            for number in numbers:
                recipe = await self.recipes.by_category_number(family_id, category.id, number)
                if recipe is None:
                    warnings.append(f"{category.title} #{number}: рецепт не найден")
                    continue
                found.append(recipe)
        return found, warnings

    async def recipes_by_ids(self, family_id: int, recipe_ids: set[int]) -> list[Recipe]:
        found = []
        for recipe_id in sorted(recipe_ids):
            recipe = await self.recipes.by_id(family_id, recipe_id)
            if recipe is not None:
                found.append(recipe)
        return found

    async def delete_recipe(self, family_id: int, category_word: str, number: int) -> bool:
        return await self.delete_recipe_with_source(family_id, category_word, number) is not None

    async def get_recipe_by_category_number(
        self,
        family_id: int,
        category_word: str,
        number: int,
    ) -> Recipe | None:
        slug = CATEGORY_WORDS.get(category_word.lower())
        if slug is None:
            raise ValueError("категория должна быть: завтрак, обед или ужин")
        category = await self.categories.by_slug(slug)
        if category is None:
            return None
        return await self.recipes.by_category_number(family_id, category.id, number)

    @stable_write
    async def delete_recipe_with_source(
        self,
        family_id: int,
        category_word: str,
        number: int,
    ) -> Recipe | None:
        slug = CATEGORY_WORDS.get(category_word.lower())
        if slug is None:
            raise ValueError("категория должна быть: завтрак, обед или ужин")
        category = await self.categories.by_slug(slug)
        if category is None:
            return None
        recipe = await self.recipes.by_category_number(family_id, category.id, number)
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
        recipe = await self.recipes.by_id(family_id, recipe_id)
        if recipe is None:
            return None
        await self.session.delete(recipe)
        await commit_write(self.session)
        return recipe
