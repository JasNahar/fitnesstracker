"""AI coach chat, meal plans (from history or custom), RAG inspection and status."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .. import store
from ..agent import ask_coach, suggest_plan
from ..auth import current_user
from ..clock import today
from ..llm import LLMS
from ..planner import generate_plan, history_preferences, plan_notes
from ..rag import get_rag

router = APIRouter(prefix="/api", tags=["coach"])


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1500)


class HistoryPlanIn(BaseModel):
    days: int = Field(7, ge=1, le=7)
    meals_per_day: int | None = Field(None, ge=3, le=5)
    save: bool = True


class CustomPlanIn(BaseModel):
    request: str = Field("", max_length=800)
    days: int = Field(3, ge=1, le=7)
    save: bool = True


class SavePlanIn(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    kind: str = "custom"
    plan: dict
    notes: str = ""
    request: str = ""


@router.post("/coach/chat")
async def chat(body: ChatIn, user=Depends(current_user)):
    return await run_in_threadpool(ask_coach, user["id"], body.message.strip())


@router.get("/coach/history")
def chat_history(user=Depends(current_user)):
    return store.chat_history(user["id"], 40)


@router.delete("/coach/history")
def clear(user=Depends(current_user)):
    store.clear_chat(user["id"])
    return {"ok": True}


def _history_plan(uid: int, body: HistoryPlanIn) -> dict:
    answers, targets = store.require_targets(uid)
    logs = store.logs_between(uid, (today() - timedelta(days=28)).isoformat(), today().isoformat())
    hp = history_preferences(logs, targets)
    prefs = {**store.plan_prefs(answers), "favourite_ids": hp["favourite_ids"], "focus": hp["focus"]}
    plan = generate_plan(targets, prefs, body.days, body.meals_per_day or answers.get("meals_per_day", 4))
    plan["insights"] = hp["insights"] or ["No food logged yet, so this plan uses your onboarding answers. "
                                          "Log a few days of meals to personalise it further."]
    notes, by = plan_notes(plan, store.profile_text(uid), "a plan based on my eating history")
    title = f"{body.days}-day plan from my history"
    pid = store.save_plan(uid, title, "history", plan, notes) if body.save else None
    return {"id": pid, "title": title, "kind": "history", "notes": notes, "notes_by": by, **plan}


@router.post("/plans/from-history")
async def plan_from_history(body: HistoryPlanIn, user=Depends(current_user)):
    return await run_in_threadpool(_history_plan, user["id"], body)


def _custom_plan(uid: int, body: CustomPlanIn) -> dict:
    out = suggest_plan(uid, body.request, body.days)
    pid = store.save_plan(uid, out["title"], "custom", out["plan"], out["notes"], body.request) if body.save else None
    return {"id": pid, "title": out["title"], "kind": "custom", "request": body.request, "notes": out["notes"],
            "notes_by": out["notes_by"], "parsed": out["parsed"], **out["plan"]}


@router.post("/plans/custom")
async def plan_custom(body: CustomPlanIn, user=Depends(current_user)):
    return await run_in_threadpool(_custom_plan, user["id"], body)


@router.post("/plans")
def save_plan(body: SavePlanIn, user=Depends(current_user)):
    days = body.plan.get("days")
    if not isinstance(days, list) or not days or not all(isinstance(d, dict) and isinstance(d.get("meals"), list)
                                                          for d in days):
        raise HTTPException(422, "That plan has no days to save.")
    return {"id": store.save_plan(user["id"], body.title, body.kind, body.plan, body.notes, body.request)}


@router.get("/plans")
def plans(user=Depends(current_user)):
    return store.list_plans(user["id"])


@router.get("/plans/{plan_id}")
def plan(plan_id: int, user=Depends(current_user)):
    return store.get_plan(user["id"], plan_id)


@router.delete("/plans/{plan_id}")
def delete_plan(plan_id: int, user=Depends(current_user)):
    if not store.delete_plan(user["id"], plan_id):
        raise HTTPException(404, "Not found")
    return {"ok": True}


@router.get("/rag/search")
def rag_search(q: str, kind: str = "foods", k: int = 5):
    from ..agent import search_foods_impl

    if kind == "knowledge":
        return get_rag().knowledge.search(q, k=max(1, min(k, 10)))
    return search_foods_impl(q, limit=k)


@router.get("/status")
def status():
    from ..db import URL

    return {"agentic": bool(LLMS), "llm": [f"Gemini ({n})" for n, _ in LLMS] or ["none (offline mode)"],
            "rag": get_rag().status(), "framework": "LangGraph", "architecture": "multi-agent (supervisor + specialists)",
            "agents": ["supervisor", "nutritionist", "meal_planner", "food_logger", "fitness_coach"],
            "database": "postgres" if URL.startswith("postgresql") else "sqlite"}
