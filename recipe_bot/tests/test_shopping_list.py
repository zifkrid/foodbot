from types import SimpleNamespace

from app.services.shopping_list_service import ShoppingListService, parse_plan_text


def ingredient(name: str, amount: float, unit: str):
    return SimpleNamespace(normalized_name=name, amount=amount, unit=unit, raw_text=name)


def test_parse_plan_text() -> None:
    plan = parse_plan_text("завтраки: 1, 2, 3, обеды: 3, 4, 7, ужины: 6, 3, 8")
    assert plan == {"breakfast": [1, 2, 3], "lunch": [3, 4, 7], "dinner": [6, 3, 8]}


def test_parse_plan_text_allows_single_category() -> None:
    plan = parse_plan_text("завтраки: 1, 2")
    assert plan == {"breakfast": [1, 2]}


def test_duplicate_recipe_number_does_not_double_amount() -> None:
    assert parse_plan_text("завтраки: 1, 1") == {"breakfast": [1]}


def test_build_shopping_list_sums_compatible_units() -> None:
    recipes = [
        SimpleNamespace(ingredients=[ingredient("мука", 1, "кг"), ingredient("молоко", 500, "мл")]),
        SimpleNamespace(ingredients=[ingredient("мука", 300, "г"), ingredient("молоко", 1, "л")]),
    ]
    text = ShoppingListService().build(recipes).to_text()
    assert "мука: 1300 г" in text
    assert "молоко: 1500 мл" in text


def test_build_shopping_list_skips_instruction_rows_saved_as_ingredients() -> None:
    recipes = [
        SimpleNamespace(
            ingredients=[
                ingredient("яйцо", 3, "шт"),
                SimpleNamespace(
                    normalized_name="взбить яйца",
                    amount=1,
                    unit=None,
                    raw_text="1. Взбить яйца.",
                ),
            ]
        )
    ]
    text = ShoppingListService().build(recipes).to_text()
    assert "яйцо: 3 шт" in text
    assert "Взбить" not in text


def test_build_shopping_list_merges_declensions_and_formats_approximate_units() -> None:
    recipes = [
        SimpleNamespace(
            ingredients=[
                ingredient("сыр", 50, "г"),
                ingredient("сыр", 50, "г"),
                ingredient("творог", 200, "г"),
                ingredient("творог", 200, "г"),
                ingredient("разрыхлитель", 0.5, "ч.л."),
                ingredient("разрыхлитель", 0.5, "ч.л."),
                SimpleNamespace(
                    normalized_name="соль",
                    amount=None,
                    unit="щепотка",
                    raw_text="щепотка соли",
                ),
                SimpleNamespace(
                    normalized_name="соль",
                    amount=0.5,
                    unit="ч.л.",
                    raw_text="соль 0.5 ч.л.",
                ),
                SimpleNamespace(
                    normalized_name="соль",
                    amount=None,
                    unit="по вкусу",
                    raw_text="соль по вкусу",
                ),
                SimpleNamespace(
                    normalized_name="соль",
                    amount=None,
                    unit=None,
                    raw_text="соль",
                ),
            ]
        )
    ]
    text = ShoppingListService().build(recipes).to_text()
    assert "сыр: 100 г" in text
    assert "творог: 400 г" in text
    assert "разрыхлитель: упаковка (по необходимости)" in text
    assert text.count("соль: упаковка (по необходимости)") == 1


def test_build_shopping_list_renormalizes_stored_names_and_marks_sweetener_approximate() -> None:
    recipes = [
        SimpleNamespace(
            ingredients=[
                ingredient("дижонская горчиц", 10, "г"),
                ingredient("картошк", 200, "г"),
                ingredient("маринованные огурца", 100, "г"),
                ingredient("руккол", 15, "г"),
                ingredient("манная круп", 30, "г"),
                ingredient("масло для жарка", 5, "г"),
                ingredient("сахарозаменитель", 1, "г"),
            ]
        )
    ]

    text = ShoppingListService().build(recipes).to_text()

    assert "дижонская горчица: 10 г" in text
    assert "картошка: 200 г" in text
    assert "маринованные огурцы: 100 г" in text
    assert "руккола: 15 г" in text
    assert "манная крупа: 30 г" in text
    assert "масло для жарки: 5 г" in text
    assert "сахарозаменитель: упаковка (по необходимости)" in text
    assert "горчиц: 10 г" not in text
    assert "картошк: 200 г" not in text
    assert "маринованные огурца: 100 г" not in text
    assert "манная круп: 30 г" not in text
    assert "масло для жарка: 5 г" not in text


def test_build_shopping_list_repairs_newly_normalized_stored_names() -> None:
    recipes = [
        SimpleNamespace(
            ingredients=[
                ingredient("молок", 200, "мл"),
                ingredient("паприк", 5, "г"),
                ingredient("сметан", 200, "г"),
                ingredient("семечек тыквенных", 30, "г"),
                ingredient("греческого йогурт", 200, "г"),
            ]
        )
    ]

    text = ShoppingListService().build(recipes).to_text()

    assert "молоко: 200 мл" in text
    assert "паприка: 5 г" in text
    assert "сметана: 200 г" in text
    assert "тыквенные семечки: 30 г" in text
    assert "греческий йогурт: 200 г" in text


def test_build_shopping_list_marks_sesame_approximate_and_rounds_lemons_to_pieces() -> None:
    recipes = [
        SimpleNamespace(
            ingredients=[
                ingredient("кунжута", 1, "ч.л."),
                ingredient("лимона", 0.5, "шт"),
                ingredient("лимон", 0.25, "шт"),
            ]
        )
    ]

    text = ShoppingListService().build(recipes).to_text()

    assert "кунжут: упаковка (по необходимости)" in text
    assert "лимон: 1 шт" in text
