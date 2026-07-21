from collections.abc import Set as AbstractSet

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup


MENU_RECIPES = "Рецепты"
MENU_PLAN = "План меню"


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=MENU_RECIPES), KeyboardButton(text=MENU_PLAN)],
        ],
        resize_keyboard=True,
        input_field_placeholder="Выберите действие",
    )


def category_keyboard(categories) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=category.title, callback_data=f"category:{category.id}")]
        for category in categories
    ]
    rows.append([InlineKeyboardButton(text="Назад в меню", callback_data="menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def recipe_list_keyboard(recipes) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=f"{recipe.number_in_category}. {recipe.title}",
                callback_data=f"recipe:{recipe.id}:{recipe.category_id}",
            )
        ]
        for recipe in recipes
    ]
    rows.append([InlineKeyboardButton(text="Назад к категориям", callback_data="recipes:categories")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def recipe_category_back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Назад к категориям", callback_data="recipes:categories")],
            [InlineKeyboardButton(text="Назад в меню", callback_data="menu:main")],
        ]
    )


def recipe_card_keyboard(recipe_id: int, category_id: int | None = None) -> InlineKeyboardMarkup:
    back_callback = f"category:{category_id}" if category_id is not None else "recipes:categories"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Назад к рецептам", callback_data=back_callback),
                InlineKeyboardButton(text="Категории", callback_data="recipes:categories"),
            ],
            [InlineKeyboardButton(text="Добавить в план", callback_data=f"plan:add:{recipe_id}")],
            [InlineKeyboardButton(text="Редактировать", callback_data=f"edit:menu:{recipe_id}")],
            [InlineKeyboardButton(text="Удалить", callback_data=f"delete:confirm:{recipe_id}")],
        ]
    )


def recipe_edit_keyboard(recipe_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Название", callback_data=f"edit:title:{recipe_id}")],
            [InlineKeyboardButton(text="Ингредиенты", callback_data=f"edit:ingredients:{recipe_id}")],
            [InlineKeyboardButton(text="Шаги", callback_data=f"edit:steps:{recipe_id}")],
            [InlineKeyboardButton(text="Назад к рецепту", callback_data=f"recipe:{recipe_id}")],
        ]
    )


def delete_confirmation_keyboard(recipe_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Да, удалить", callback_data=f"delete:yes:{recipe_id}")],
            [InlineKeyboardButton(text="Отмена", callback_data=f"delete:cancel:{recipe_id}")],
        ]
    )


def upload_draft_keyboard(draft_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Сохранить", callback_data=f"upload:save:{draft_id}")],
            [InlineKeyboardButton(text="Изменить название", callback_data=f"upload:title:{draft_id}")],
            [InlineKeyboardButton(text="Изменить ингредиенты", callback_data=f"upload:items:{draft_id}")],
            [InlineKeyboardButton(text="Изменить шаги", callback_data=f"upload:steps:{draft_id}")],
            [InlineKeyboardButton(text="Отменить", callback_data=f"upload:cancel:{draft_id}")],
        ]
    )


def plan_mode_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Выбрать рецепты кнопками", callback_data="plan:buttons")],
            [InlineKeyboardButton(text="Ввести номера текстом", callback_data="plan:text")],
            [InlineKeyboardButton(text="Назад в меню", callback_data="menu:main")],
        ]
    )


def plan_text_cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Назад к выбору режима", callback_data="plan:text_cancel")]]
    )


def plan_category_keyboard(categories) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=category.title, callback_data=f"plan:category:{category.id}")]
        for category in categories
    ]
    rows.append([InlineKeyboardButton(text="Сформировать список закупок", callback_data="plan:finish")])
    rows.append([InlineKeyboardButton(text="Очистить выбор", callback_data="plan:clear")])
    rows.append([InlineKeyboardButton(text="Назад к выбору режима", callback_data="plan:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def plan_recipe_keyboard(recipes, selected_recipe_ids: AbstractSet[int]) -> InlineKeyboardMarkup:
    rows = []
    for recipe in recipes:
        mark = "[x] " if recipe.id in selected_recipe_ids else ""
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{mark}{recipe.number_in_category}. {recipe.title}",
                    callback_data=f"plan:toggle:{recipe.id}",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="Назад к категориям", callback_data="plan:buttons")])
    rows.append([InlineKeyboardButton(text="Сформировать список закупок", callback_data="plan:finish")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
