from app.services.recipe_parser import RecipeParser


def test_recipe_parser_extracts_sections() -> None:
    text = """
    Омлет
    Ингредиенты:
    яйца 3 шт
    молоко 200 мл
    Приготовление:
    1. Взбить яйца.
    2. Жарить на сковороде.
    """
    recipe = RecipeParser().parse(text)
    assert recipe.title == "Омлет"
    assert len(recipe.ingredients) == 2
    assert recipe.ingredients[0].normalized_name == "яйцо"
    assert recipe.steps == ["Взбить яйца.", "Жарить на сковороде."]


def test_recipe_parser_does_not_put_steps_into_ingredients_without_step_header() -> None:
    text = """
    Омлет
    Ингредиенты:
    яйца 3 шт
    молоко 200 мл
    1. Взбить яйца.
    2. Жарить на сковороде.
    """
    recipe = RecipeParser().parse(text)
    assert [item.normalized_name for item in recipe.ingredients] == ["яйцо", "молоко"]
    assert recipe.steps == ["Взбить яйца.", "Жарить на сковороде."]
