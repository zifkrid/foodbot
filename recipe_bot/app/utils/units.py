from dataclasses import dataclass


UNIT_ALIASES = {
    "г": "г",
    "гр": "г",
    "грамм": "г",
    "грамма": "г",
    "граммов": "г",
    "кг": "кг",
    "мл": "мл",
    "л": "л",
    "шт": "шт",
    "штук": "шт",
    "ч.л": "ч.л.",
    "ч.л.": "ч.л.",
    "ч л": "ч.л.",
    "чайная ложка": "ч.л.",
    "чайные ложки": "ч.л.",
    "ст.л": "ст.л.",
    "ст.л.": "ст.л.",
    "ст л": "ст.л.",
    "столовая ложка": "ст.л.",
    "столовые ложки": "ст.л.",
    "щепотка": "щепотка",
    "щепотки": "щепотка",
    "по вкусу": "по вкусу",
    "горсть": "горсть",
}

APPROXIMATE_UNITS = {"ч.л.", "ст.л.", "щепотка", "по вкусу", "горсть"}


@dataclass
class UnitValue:
    amount: float
    unit: str


def normalize_unit(unit: str | None) -> str | None:
    if unit is None:
        return None
    normalized = " ".join(unit.lower().replace(",", ".").split())
    normalized = normalized.replace(" .", ".")
    return UNIT_ALIASES.get(normalized, normalized)


def convert_to_base(amount: float, unit: str) -> UnitValue:
    unit = normalize_unit(unit) or unit
    if unit == "кг":
        return UnitValue(amount * 1000, "г")
    if unit == "л":
        return UnitValue(amount * 1000, "мл")
    return UnitValue(amount, unit)


def units_compatible(left: str, right: str) -> bool:
    left_base = convert_to_base(1, left).unit
    right_base = convert_to_base(1, right).unit
    return left_base == right_base


def is_approximate_unit(unit: str | None) -> bool:
    return normalize_unit(unit) in APPROXIMATE_UNITS


def format_amount(amount: float) -> str:
    if amount == int(amount):
        return str(int(amount))
    return f"{amount:.2f}".rstrip("0").rstrip(".")
