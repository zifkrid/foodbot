import re
from math import ceil

from app.schemas.shopping_list import ShoppingList, ShoppingListItem
from app.utils.text import is_likely_instruction, normalize_name
from app.utils.units import UnitValue, convert_to_base, is_approximate_unit, units_compatible

CATEGORY_ALIASES = {
    "завтрак": "breakfast",
    "завтраки": "breakfast",
    "обед": "lunch",
    "обеды": "lunch",
    "ужин": "dinner",
    "ужины": "dinner",
}
APPROXIMATE_PRODUCT_NAMES = {"кунжут", "сахарозаменитель", "подсластитель"}
ROUND_UP_TO_PIECE_PRODUCT_NAMES = {"лимон"}


def parse_plan_text(text: str) -> dict[str, list[int]]:
    pattern = re.compile(r"(завтраки?|обеды?|ужины?)\s*:\s*([^:]+?)(?=,\s*(?:завтраки?|обеды?|ужины?)\s*:|$)", re.I)
    result: dict[str, list[int]] = {}
    for category, numbers in pattern.findall(text):
        slug = CATEGORY_ALIASES[category.lower()]
        recipe_numbers = result.setdefault(slug, [])
        seen_numbers = set(recipe_numbers)
        for number in (int(item) for item in re.findall(r"\d+", numbers)):
            if number not in seen_numbers:
                recipe_numbers.append(number)
                seen_numbers.add(number)
    if not result:
        raise ValueError("ожидаю формат: завтраки: 1, 2, обеды: 3")
    return result


class ShoppingListService:
    def build(self, recipes) -> ShoppingList:
        grouped: dict[tuple[str, str | None], UnitValue] = {}
        approximate_names: set[str] = set()
        loose: list[ShoppingListItem] = []

        for recipe in recipes:
            for ingredient in recipe.ingredients:
                unit = ingredient.unit
                amount = ingredient.amount
                raw_text = getattr(ingredient, "raw_text", "")
                key_name = normalize_name(getattr(ingredient, "normalized_name", None) or getattr(ingredient, "name", None) or raw_text)
                if is_likely_instruction(raw_text):
                    continue
                if is_approximate_unit(unit) or key_name in APPROXIMATE_PRODUCT_NAMES:
                    approximate_names.add(key_name)
                    continue
                if amount is None or unit is None:
                    loose.append(ShoppingListItem(name=key_name, amount=None, unit=None))
                    continue
                base = convert_to_base(amount, unit)
                key = (key_name, base.unit if units_compatible(unit, base.unit) else unit)
                if key not in grouped:
                    grouped[key] = UnitValue(base.amount, base.unit)
                else:
                    grouped[key].amount += base.amount

        items = [
            ShoppingListItem(
                name=name,
                amount=max(1, ceil(value.amount)) if name in ROUND_UP_TO_PIECE_PRODUCT_NAMES and value.unit == "шт" else value.amount,
                unit=value.unit,
            )
            for (name, _), value in sorted(grouped.items())
        ]
        grouped_names = {item.name for item in items}
        items.extend(
            ShoppingListItem(name=name, amount=None, unit="по вкусу")
            for name in sorted(approximate_names)
        )
        represented_names = grouped_names | approximate_names
        loose_seen = set()
        for item in loose:
            if item.name in represented_names or item.name in loose_seen:
                continue
            loose_seen.add(item.name)
            items.append(item)
        return ShoppingList(items=items)
