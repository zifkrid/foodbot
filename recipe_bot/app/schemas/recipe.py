from pydantic import BaseModel


class ParsedIngredient(BaseModel):
    raw_text: str
    name: str
    normalized_name: str
    amount: float | None = None
    unit: str | None = None


class ParsedRecipe(BaseModel):
    title: str
    ingredients: list[ParsedIngredient]
    steps: list[str]
