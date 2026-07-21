from types import MappingProxyType
from typing import Final, Mapping


_CATEGORY_ALIASES: Final[dict[str, str]] = {
    "завтрак": "breakfast",
    "завтраки": "breakfast",
    "обед": "lunch",
    "обеды": "lunch",
    "ужин": "dinner",
    "ужины": "dinner",
}
CATEGORY_ALIASES: Final[Mapping[str, str]] = MappingProxyType(_CATEGORY_ALIASES)
CATEGORY_PATTERN: Final[str] = "|".join(sorted(CATEGORY_ALIASES, key=len, reverse=True))


def category_slug(word: str) -> str | None:
    return CATEGORY_ALIASES.get(word.strip().lower())
