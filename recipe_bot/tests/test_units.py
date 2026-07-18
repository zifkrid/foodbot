from app.utils.units import convert_to_base, units_compatible


def test_convert_weight_to_base() -> None:
    assert convert_to_base(1.5, "кг").amount == 1500
    assert convert_to_base(500, "г").unit == "г"


def test_compatible_units() -> None:
    assert units_compatible("кг", "г")
    assert units_compatible("л", "мл")
    assert not units_compatible("г", "мл")
