"""Offline tests (no API key needed): dataset pipeline, targets, planner, RAG, agent tools and the API."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.pop("GOOGLE_API_KEY", None)
os.environ.pop("GEMINI_API_KEY", None)
os.environ.pop("DATABASE_URL", None)
os.environ["DB_PATH"] = str(Path(tempfile.mkdtemp()) / "test.db")
sys.path.insert(0, str(ROOT / "fitdhaba" / "backend"))
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.agent import _local_plan_request, build_tools, search_foods_impl  # noqa: E402
from app.foods import FOODS, diet_ok, name_search  # noqa: E402
from app.main import app  # noqa: E402
from app.nutrition import bmi_category, compute_targets  # noqa: E402
from app.planner import generate_plan  # noqa: E402
from app.rag import get_rag  # noqa: E402

client = TestClient(app)
ANSWERS = {"name": "Test", "age": 30, "gender": "female", "height_cm": 160, "weight_kg": 70, "target_weight_kg": 62,
           "activity": "light", "goal": "weight_loss", "pace": "normal", "diet": "vegetarian",
           "cuisine": ["South Indian"], "conditions": ["hypertension"], "likes": "idli", "dislikes": "karela",
           "allergies": "", "meals_per_day": 4}


def signup(email="a@example.test"):
    r = client.post("/api/auth/signup", json={"name": "Test", "email": email, "password": "password123"})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


# --- Dataset pipeline ------------------------------------------------------------------------------

def test_dataset_is_clean_and_per_100g():
    assert len(FOODS) > 1500
    for f in FOODS:
        assert 0 < f["calories"] <= 900
        atwater = 4 * (f["protein"] + f["carbs"]) + 9 * f["fat"]
        assert atwater - f["calories"] <= max(60, 0.35 * atwater) + 1, f["name"]
        assert f["diet"] in ("vegan", "vegetarian", "eggetarian", "non_vegetarian")
        assert f["serving_g"] > 0 and f["meal_slots"]


def test_diet_filters():
    chicken = next(f for f in FOODS if "chicken" in f["name"].lower())
    assert chicken["diet"] == "non_vegetarian" and not diet_ok(chicken, "vegetarian")
    assert all(not f["jain_friendly"] for f in FOODS if "potato" in f["name"].lower() and f["source"] == "Home-cooked")


def test_name_search_prefers_exact():
    assert name_search("roti")[0]["name"] == "Chapati/Roti"
    assert name_search("idli")[0]["name"] == "Idli"


# --- Targets and planner -----------------------------------------------------------------------------

def test_targets():
    t = compute_targets(ANSWERS)
    assert 1200 <= t["calories"] < t["tdee"]
    assert t["sodium"] == 1500  # hypertension
    assert bmi_category(23.5) == "Overweight"  # Asian-Indian cut-off


def test_planner_hits_calories_and_respects_diet():
    t = compute_targets(ANSWERS)
    plan = generate_plan(t, {"diet": "vegetarian", "conditions": ["hypertension"], "avoid": "karela"}, 2, 4, seed=7)
    for day in plan["days"]:
        assert abs(day["totals"]["calories"] - t["calories"]) <= t["calories"] * 0.15
        for meal in day["meals"]:
            for it in meal["items"]:
                food = next(f for f in FOODS if f["id"] == it["food_id"])
                assert diet_ok(food, "vegetarian") and "karela" not in food["name"].lower()


def test_local_plan_request():
    out = _local_plan_request("3 day high protein south indian, no paneer", 1)
    assert out["days"] == 3 and out["avoid"] == ["paneer"] and "high_protein" in out["focus"]


# --- RAG and tools --------------------------------------------------------------------------------

def test_rag_retrieves_guidelines():
    hits = get_rag().knowledge.search("how much salt with high blood pressure", k=3)
    assert hits and any("sodium" in h["text"].lower() or "salt" in h["text"].lower() for h in hits)


def test_search_foods_tool():
    res = search_foods_impl("paneer", "vegetarian", limit=5)
    assert res and all(r["diet"] != "non_vegetarian" for r in res)


# --- API -----------------------------------------------------------------------------------------

def test_auth_flow():
    h = signup("auth@example.test")
    assert client.get("/api/me", headers=h).json()["onboarded"] is False
    assert client.post("/api/auth/login", json={"email": "auth@example.test", "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "AUTH@example.test", "password": "password123"}).status_code == 200
    assert client.get("/api/me").status_code in (401, 403)
    assert client.get("/api/today", headers=h).status_code == 409  # not onboarded yet


def test_full_journey():
    h = signup("journey@example.test")
    me = client.put("/api/profile", json=ANSWERS, headers=h).json()
    assert me["onboarded"] and me["targets"]["calories"] > 0
    food = client.get("/api/foods?q=idli", headers=h).json()[0]
    assert client.post("/api/log", json={"food_id": food["id"], "servings": 2, "meal": "breakfast"}, headers=h).status_code == 200
    today = client.get("/api/today", headers=h).json()
    assert today["totals"]["calories"] > 0 and today["meals"]["breakfast"]
    parsed = client.post("/api/log/parse", json={"text": "2 roti and dal"}, headers=h).json()
    assert parsed["items"] and parsed["items"][0]["matches"]
    client.post("/api/water", json={"ml": 500}, headers=h)
    client.post("/api/weight", json={"weight_kg": 69}, headers=h)
    w = client.post("/api/workouts", json={"activity": "walking", "minutes": 30}, headers=h).json()
    assert w["calories"] > 0
    prog = client.get("/api/progress", headers=h).json()
    assert prog["start_kg"] == 70 and prog["current_kg"] == 69 and len(prog["markers"]) == 5
    assert 0 < prog["progress_pct"] < 100
    plan = client.post("/api/plans/from-history", json={"days": 2, "save": True}, headers=h).json()
    assert plan["id"] and len(plan["days"]) == 2 and plan["insights"]
    custom = client.post("/api/plans/custom", json={"request": "south indian, no paneer", "days": 1}, headers=h).json()
    assert custom["parsed"]["avoid"] == ["paneer"]
    assert len(client.get("/api/plans", headers=h).json()) == 2
    chat = client.post("/api/coach/chat", json={"message": "protein in dal?"}, headers=h).json()
    assert chat["answer"]
    export = client.get("/api/me/export", headers=h).json()
    assert export["food_logs"] and export["plans"]
    assert client.delete("/api/me", headers=h).status_code == 200


def test_users_are_isolated():
    a, b = signup("iso-a@example.test"), signup("iso-b@example.test")
    client.put("/api/profile", json=ANSWERS, headers=a)
    client.put("/api/profile", json=ANSWERS, headers=b)
    food = client.get("/api/foods?q=dal", headers=a).json()[0]
    log = client.post("/api/log", json={"food_id": food["id"], "grams": 150, "meal": "lunch"}, headers=a).json()
    assert client.get("/api/today", headers=b).json()["totals"]["calories"] == 0
    assert client.delete(f"/api/log/{log['id']}", headers=b).status_code == 404


def test_frontend_served():
    assert "FitDhaba" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200
    assert "FitDhaba" in client.get("/plans").text  # SPA fallback


def test_input_validation():
    h = signup("valid@example.test")
    assert client.put("/api/profile", json={**ANSWERS, "age": 5}, headers=h).status_code == 422
    assert client.put("/api/profile", json={**ANSWERS, "height_cm": 40}, headers=h).status_code == 422
    client.put("/api/profile", json=ANSWERS, headers=h)
    food = client.get("/api/foods?q=idli", headers=h).json()[0]
    assert client.post("/api/log", json={"food_id": food["id"], "grams": 50, "day": "2099-01-01"}, headers=h).status_code == 422
    assert client.post("/api/log", json={"food_id": food["id"], "grams": 50, "day": "nope"}, headers=h).status_code == 422
    assert client.post("/api/weight", json={"weight_kg": 70, "day": "2099-01-01"}, headers=h).status_code == 422
    assert client.get("/api/foods?q=zzzzqqq", headers=h).json() == []
    assert client.post("/api/plans", json={"title": "x", "plan": {}}, headers=h).status_code == 422


def test_multi_agent_graph_and_routing():
    from app.agent import AGENTS, build_graph, keyword_route

    h = signup("graph@example.test")
    client.put("/api/profile", json=ANSWERS, headers=h)
    uid = client.get("/api/me", headers=h).json()["user"]["id"]
    graph, _ = build_graph(uid)
    nodes = set(graph.get_graph().nodes)
    assert {"retrieve", "supervisor", "finalize", *AGENTS} <= nodes
    assert [s["agent"] for s in keyword_route("I had 2 idli, what should I eat for dinner?")] == ["food_logger",
                                                                                                    "nutritionist"]
    assert keyword_route("I walked 30 minutes")[0]["agent"] == "fitness_coach"
    assert keyword_route("make a 3 day diet plan")[0]["agent"] == "meal_planner"
    chat = client.post("/api/coach/chat", json={"message": "I ran 20 minutes"}, headers=h).json()
    assert chat["agents"][0]["agent"] == "fitness_coach"
    assert "multi-agent" in client.get("/api/status").json()["architecture"]
