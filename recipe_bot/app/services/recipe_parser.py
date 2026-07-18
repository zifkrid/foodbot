import re

from app.schemas.recipe import ParsedIngredient, ParsedRecipe
from app.services.ingredient_normalizer import AMOUNT_RE, IngredientNormalizer
from app.utils.text import clean_line, is_likely_instruction


INGREDIENT_HEADERS = {"ингредиенты", "состав"}
STEP_HEADERS = {"приготовление", "шаги", "способ приготовления"}


class RecipeParser:
    def __init__(self) -> None:
        self.normalizer = IngredientNormalizer()

    def parse(self, text: str) -> ParsedRecipe:
        lines = [clean_line(line) for line in text.splitlines()]
        lines = [line for line in lines if line]
        if not lines:
            raise ValueError("OCR не вернул текст.")

        title = self._extract_title(lines)
        ingredient_lines, step_lines = self._split_sections(lines)
        ingredients = [self.normalizer.parse(line) for line in ingredient_lines if line]
        steps = self._parse_steps(step_lines)

        if not ingredients:
            ingredients = self._fallback_ingredients(lines)
        if not steps:
            step_source = [line for line in lines[1:] if not self._is_ingredient_line(line)]
            steps = self._parse_steps(step_source) or [" ".join(lines[1:]).strip() or title]

        return ParsedRecipe(title=title, ingredients=ingredients, steps=steps)

    def _extract_title(self, lines: list[str]) -> str:
        first = lines[0].strip(" :-")
        if first.lower() in INGREDIENT_HEADERS and len(lines) > 1:
            return lines[1]
        return first[:255]

    def _split_sections(self, lines: list[str]) -> tuple[list[str], list[str]]:
        ingredients: list[str] = []
        steps: list[str] = []
        section = "title"
        for line in lines[1:]:
            low = line.lower().strip(":")
            if low in INGREDIENT_HEADERS:
                section = "ingredients"
                continue
            if low in STEP_HEADERS:
                section = "steps"
                continue

            if section == "ingredients":
                if self._is_step_line(line):
                    section = "steps"
                    steps.append(line)
                elif self._is_ingredient_line(line):
                    ingredients.append(line)
                else:
                    steps.append(line)
                continue

            if section == "steps":
                steps.append(line)

        return ingredients, steps

    def _parse_steps(self, lines: list[str]) -> list[str]:
        result = []
        for line in lines:
            cleaned = re.sub(r"^\s*\d+[\).]\s*", "", line).strip()
            if cleaned:
                result.append(cleaned)
        return result

    def _fallback_ingredients(self, lines: list[str]) -> list[ParsedIngredient]:
        candidates = [
            line
            for line in lines[1:]
            if self._is_ingredient_line(line) and not self._is_step_line(line)
        ]
        return [self.normalizer.parse(line) for line in candidates[:20]]

    def _is_ingredient_line(self, line: str) -> bool:
        if is_likely_instruction(line):
            return False
        if AMOUNT_RE.search(line):
            return True
        return len(line.split()) <= 5 and not line.endswith(".")

    def _is_step_line(self, line: str) -> bool:
        return is_likely_instruction(line)
