from pydantic import BaseModel

from app.utils.units import format_amount, is_approximate_unit


class ShoppingListItem(BaseModel):
    name: str
    amount: float | None
    unit: str | None

    def to_text(self) -> str:
        if is_approximate_unit(self.unit):
            return f"- {self.name}: упаковка (по необходимости)"
        if self.amount is None or self.unit is None:
            return f"- {self.name}"
        return f"- {self.name}: {format_amount(self.amount)} {self.unit}"


class ShoppingList(BaseModel):
    items: list[ShoppingListItem]

    def to_text(self) -> str:
        if not self.items:
            return "Список закупок пуст."
        return "Список закупок:\n" + "\n".join(item.to_text() for item in self.items)
