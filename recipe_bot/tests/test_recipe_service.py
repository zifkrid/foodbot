from app.services.recipe_service import RecipeService


def test_parse_ingredient_lines_for_editing() -> None:
    service = RecipeService(session=None)

    ingredients = service.parse_ingredient_lines("- Мука 100 г\n- яйца 2 шт\n\nсоль по вкусу")

    assert [item.normalized_name for item in ingredients] == ["мука", "яйцо", "соль"]
    assert ingredients[0].amount == 100
    assert ingredients[0].unit == "г"


def test_parse_step_lines_for_editing() -> None:
    service = RecipeService(session=None)

    steps = service.parse_step_lines("1. Смешать ингредиенты\n2) Выпекать 20 минут\n- Остудить")

    assert steps == ["Смешать ингредиенты", "Выпекать 20 минут", "Остудить"]
