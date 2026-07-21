import pytest

from app.services.ingredient_normalizer import IngredientNormalizer


def test_parse_ingredient_with_amount_and_unit() -> None:
    item = IngredientNormalizer().parse("Мука 1,5 кг")
    assert item.normalized_name == "мука"
    assert item.amount == 1.5
    assert item.unit == "кг"


def test_parse_piece_alias() -> None:
    item = IngredientNormalizer().parse("яйца 3 шт")
    assert item.normalized_name == "яйцо"
    assert item.amount == 3
    assert item.unit == "шт"


def test_percentage_before_amount_is_not_used_as_quantity() -> None:
    item = IngredientNormalizer().parse("творог 5% 200 г")

    assert item.normalized_name == "творог"
    assert item.amount == 200
    assert item.unit == "г"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("молока 200 мл", "молоко"),
        ("паприка 5 г", "паприка"),
        ("сметана 200 г", "сметана"),
        ("тыквенных семечек 30 г", "тыквенные семечки"),
        ("греческого йогурта 200 г", "греческий йогурт"),
    ],
)
def test_common_products_keep_natural_grocery_forms(raw: str, expected: str) -> None:
    assert IngredientNormalizer().parse(raw).normalized_name == expected


def test_normalizes_common_declensions_and_embedded_amounts() -> None:
    assert IngredientNormalizer().parse("сыра 50 г").normalized_name == "сыр"
    assert IngredientNormalizer().parse("творог 200 г").normalized_name == "творог"
    assert IngredientNormalizer().parse("творога 5% 200 г").normalized_name == "творог"
    assert IngredientNormalizer().parse("разрыхлителя 0.5 ч.л.").normalized_name == "разрыхлитель"
    assert IngredientNormalizer().parse("корица 0.5 ч.л.").normalized_name == "корица"
    assert IngredientNormalizer().parse("корицы 0.5 ч.л.").normalized_name == "корица"
    assert IngredientNormalizer().parse("изюм светлый горсть").normalized_name == "изюм"


def test_normalizes_russian_product_declensions_without_overstemming() -> None:
    normalizer = IngredientNormalizer()

    assert normalizer.parse("дижонская горчиц 10 г").normalized_name == "дижонская горчица"
    assert normalizer.parse("дижонской горчицы 10 г").normalized_name == "дижонская горчица"
    assert normalizer.parse("картошк 200 г").normalized_name == "картошка"
    assert normalizer.parse("маринованные огурца 100 г").normalized_name == "маринованные огурцы"
    assert normalizer.parse("руккол 15 г").normalized_name == "руккола"
    assert normalizer.parse("прованские трава по вкусу").normalized_name == "прованские травы"
    assert normalizer.parse("манная круп 30 г").normalized_name == "манная крупа"
    assert normalizer.parse("манной крупы 30 г").normalized_name == "манная крупа"
    assert normalizer.parse("масло для жарка 5 г").normalized_name == "масло для жарки"
    assert normalizer.parse("кунжута 1 ч.л.").normalized_name == "кунжут"
    assert normalizer.parse("лимона 0.5 шт").normalized_name == "лимон"
