from app.services.shopping_list_service import parse_plan_text


def test_recipe_lookup_and_plan_parser_share_russian_category_aliases() -> None:
    from app.services.category_vocabulary import CATEGORY_ALIASES, category_slug

    assert category_slug("ЗАВТРАКИ") == "breakfast"
    assert category_slug("обед") == "lunch"
    assert category_slug("ужины") == "dinner"
    assert parse_plan_text("завтраки: 2, обед: 4, ужины: 1") == {
        "breakfast": [2],
        "lunch": [4],
        "dinner": [1],
    }
    assert set(CATEGORY_ALIASES) == {"завтрак", "завтраки", "обед", "обеды", "ужин", "ужины"}
