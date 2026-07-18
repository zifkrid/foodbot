import re

from app.schemas.recipe import ParsedIngredient
from app.utils.text import normalize_name
from app.utils.units import normalize_unit


AMOUNT_RE = re.compile(
    r"(?P<amount>\d+(?:[,.]\d+)?|\d+/\d+)\s*"
    r"(?P<unit>кг|г|гр|грамм(?:а|ов)?|мл|л|шт|штук|"
    r"ст\.?\s*л\.?|ч\.?\s*л\.?|щепотк[аи]?|горст[ьи])?\b",
    re.I,
)
APPROXIMATE_RE = re.compile(r"\b(?P<unit>по вкусу|щепотк[аи]?|горст[ьи])\b", re.I)


class IngredientNormalizer:
    def parse(self, raw_text: str) -> ParsedIngredient:
        text = raw_text.strip(" -•\t")
        amount = None
        unit = None
        name = text

        match = AMOUNT_RE.search(text)
        if match:
            amount = self._parse_amount(match.group("amount"))
            unit = normalize_unit(match.group("unit"))
            name = (text[: match.start()] + text[match.end() :]).strip(" ,-")
        else:
            approximate_match = APPROXIMATE_RE.search(text)
            if approximate_match:
                unit = normalize_unit(approximate_match.group("unit"))
                name = (text[: approximate_match.start()] + text[approximate_match.end() :]).strip(" ,-")

        normalized = normalize_name(name)
        return ParsedIngredient(raw_text=raw_text, name=name or text, normalized_name=normalized, amount=amount, unit=unit)

    def _parse_amount(self, value: str) -> float:
        value = value.replace(",", ".")
        if "/" in value:
            left, right = value.split("/", 1)
            return float(left) / float(right)
        return float(value)
