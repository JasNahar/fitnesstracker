"""Meal plan generation from the user's profile and preferences."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from ..database import get_db
from ..planner import generate_plan, plan_notes

router = APIRouter(prefix="/api", tags=["plan"])


class PlanIn(BaseModel):
    user_id: str = Field("default", max_length=64)
    days: int = Field(1, ge=1, le=7)
    meals_per_day: int = Field(4, ge=3, le=5)
    diet: str = "vegetarian"
    avoid: str = Field("", max_length=300)
    likes: str = Field("", max_length=300)
    seed: int | None = None
    ai_notes: bool = True


def build_plan(body: PlanIn) -> dict:
    row = get_db().execute("SELECT * FROM profile WHERE user_id=?", (body.user_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Set up your profile first (Setup tab), so the plan can use your targets.")
    plan = generate_plan(dict(row), body.days, body.meals_per_day, body.diet, body.avoid, body.likes, body.seed)
    plan["notes"], plan["notes_by"] = plan_notes(plan) if body.ai_notes else ("", "")
    return plan


@router.post("/plan")
async def create_plan(body: PlanIn):
    return await run_in_threadpool(build_plan, body)
