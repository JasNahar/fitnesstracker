import re
"""Food search and logging, water, weight, workouts and progress."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .. import store
from ..auth import current_user
from ..foods import FOODS_BY_ID, public
from ..local_nlp import parse_meal_text_local
from ..nlp import ai_available, parse_meal_text

router = APIRouter(prefix="/api", tags=["tracking"])


class LogIn(BaseModel):
    food_id: int
    grams: float | None = Field(None, gt=0, le=3000)
    servings: float | None = Field(None, gt=0, le=20)
    meal: str = "snack"
    day: str | None = None


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class WeightIn(BaseModel):
    weight_kg: float
    day: str | None = None
    waist_cm: float | None = Field(None, ge=30, le=250)
    note: str = Field("", max_length=300)


class WorkoutIn(BaseModel):
    activity: str = Field(min_length=1, max_length=60)
    minutes: float = Field(gt=0, le=600)
    day: str | None = None
    note: str = Field("", max_length=300)


class WaterIn(BaseModel):
    ml: float = Field(ge=-2000, le=3000)


def _stems(text: str) -> set[str]:
    return {w[:4] for w in re.findall(r"[a-z]{3,}", text.lower())}


def _relevant(query: str, foods: list[dict]) -> list[dict]:
    """Drop vector-search hits that share no word with the query (gibberish in, nothing out)."""
    stems = _stems(query)
    if not stems:
        return foods
    return [f for f in foods if stems & _stems(" ".join([f["name"], f.get("brand") or "", f.get("food_group") or "",
                                                         f.get("region") or "", " ".join(f.get("tags") or [])]))]


@router.get("/foods")
def search(q: str = "", limit: int = 20, user=Depends(current_user)):
    from ..agent import search_foods_impl

    diet = store.get_profile(user["id"])["answers"].get("diet") if q else None
    if not q.strip():
        return [public(FOODS_BY_ID[f["food_id"]]) for f in store.frequent_foods(user["id"], limit)]
    return _relevant(q, search_foods_impl(q, diet if diet != "jain" else "vegetarian", limit=min(max(limit, 1), 30)))


@router.get("/foods/frequent")
def frequent(user=Depends(current_user)):
    return store.frequent_foods(user["id"])


@router.get("/foods/{food_id}")
def food(food_id: int, user=Depends(current_user)):
    f = FOODS_BY_ID.get(food_id)
    if not f:
        raise HTTPException(404, "Food not found")
    return {**public(f), "ingredients": f.get("ingredients"), "meal_slots": f["meal_slots"],
            "jain_friendly": f["jain_friendly"], "contains_gluten": f["contains_gluten"]}


@router.post("/log")
def add_log(body: LogIn, user=Depends(current_user)):
    f = FOODS_BY_ID.get(body.food_id)
    if not f:
        raise HTTPException(404, "Food not found")
    grams = body.grams or (body.servings or 1) * f["serving_g"]
    return store.add_log(user["id"], body.food_id, grams, body.meal, body.day)


@router.delete("/log/{log_id}")
def delete_log(log_id: int, user=Depends(current_user)):
    if not store.delete_log(user["id"], log_id):
        raise HTTPException(404, "Not found")
    return {"ok": True}


@router.post("/log/parse")
async def parse(body: TextIn, user=Depends(current_user)):
    """Free text ("2 rotis and a katori of dal") -> candidate foods with grams, for the user to confirm."""
    from ..agent import search_foods_impl

    diet = store.get_profile(user["id"])["answers"].get("diet")
    used_ai = False
    items = []
    if ai_available():
        try:
            items = await run_in_threadpool(parse_meal_text, body.text)
            used_ai = True
        except Exception:
            items = []
    if not items:
        items = parse_meal_text_local(body.text)
    out = []
    for it in items:
        matches = search_foods_impl(it["food_name"], diet if diet != "jain" else "vegetarian", limit=4)
        matches = _relevant(it["food_name"], matches)
        out.append({"food_name": it["food_name"], "quantity": it.get("quantity", 1), "matches": matches})
    return {"used_ai": used_ai, "items": out}


@router.get("/today")
def today_view(day: str | None = None, user=Depends(current_user)):
    return store.day_summary(user["id"], day)


@router.get("/history")
def history(days: int = 14, user=Depends(current_user)):
    return store.history(user["id"], max(1, min(days, 90)))


@router.post("/water")
def water(body: WaterIn, user=Depends(current_user)):
    return {"water_ml": store.add_water(user["id"], body.ml)}


@router.post("/weight")
def weight(body: WeightIn, user=Depends(current_user)):
    return store.add_weight(user["id"], body.weight_kg, body.day, body.waist_cm, body.note)


@router.delete("/weight/{weight_id}")
def delete_weight(weight_id: int, user=Depends(current_user)):
    if not store.delete_weight(user["id"], weight_id):
        raise HTTPException(404, "Not found")
    return {"ok": True}


@router.post("/workouts")
def workout(body: WorkoutIn, user=Depends(current_user)):
    return store.add_workout(user["id"], body.activity, body.minutes, body.day, body.note)


@router.delete("/workouts/{workout_id}")
def delete_workout(workout_id: int, user=Depends(current_user)):
    if not store.delete_workout(user["id"], workout_id):
        raise HTTPException(404, "Not found")
    return {"ok": True}


@router.get("/progress")
def progress(user=Depends(current_user)):
    return store.progress(user["id"])
