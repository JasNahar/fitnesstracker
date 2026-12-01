"""Natural-language meal parsing with Gemini (structured output)."""
from pydantic import BaseModel, Field

from .llm import LLMS, invoke_with_fallback


class FoodItem(BaseModel):
    food_name: str = Field(description="Plain dish name, e.g. 'roti', 'aloo gobi', 'moong dal'")
    quantity: float = Field(description="Serving count, e.g. 2 for '2 rotis', 1 for 'a bowl of dal'")


class FoodItems(BaseModel):
    items: list[FoodItem]


def ai_available() -> bool:
    return bool(LLMS)


def parse_meal_text(text: str) -> list[dict]:
    _, result = invoke_with_fallback(
        lambda llm: llm.with_structured_output(FoodItems),
        f'Extract each distinct food or dish and its serving count from this meal description: "{text}"',
    )
    return [item.model_dump() for item in result.items]
