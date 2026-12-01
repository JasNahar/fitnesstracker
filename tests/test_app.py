"""Offline tests (no API key needed): food data, RAG retrieval, agent tools, and the API."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.pop("GOOGLE_API_KEY", None)
os.environ.pop("GEMINI_API_KEY", None)
os.environ["DB_PATH"] = str(Path(__file__).resolve().parent / "test.db")
sys.path.insert(0, str(ROOT / "fitdhaba" / "backend"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.agent import ask_coach, build_tools, search_foods_impl  # noqa: E402
from app.foods_data import FOODS  # noqa: E402
from app.main import app  # noqa: E402
from app.rag import food_tags, get_rag  # noqa: E402

client = TestClient(app)
PROFILE = {"user_id": "t1", "age": 30, "gender": "female", "weight": 60, "height": 162,
           "activity": "moderate", "goal": "weight_loss", "condition": "hypertension"}


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    Path(os.environ["DB_PATH"]).unlink(missing_ok=True)


def test_foods_loaded():
    assert len(FOODS) > 1800
    assert {"Home-cooked", "Packaged"} == {f["source"] for f in FOODS}


def test_rag_collections_built():
    status = get_rag().status()
    assert status["foods"]["documents"] == len(FOODS)
    assert status["knowledge"]["documents"] > 10


def test_food_search_finds_names_and_applies_filters():
    assert any("Roti" in f["name"] for f in search_foods_impl("roti", limit=5))
    assert search_foods_impl("palak paneer", limit=1)[0]["name"] == "Spinach paneer (Palak paneer)"
    low = search_foods_impl("", max_sodium=50, source="packaged", limit=10)
    assert low and all(f["sodium"] <= 50 and f["source"] == "Packaged" for f in low)
    veg = search_foods_impl("curry", vegetarian_only=True, limit=20)
    assert not any("chicken" in f["name"].lower() for f in veg)


def test_knowledge_retrieval_is_relevant():
    hits = get_rag().knowledge.search("how much salt with high blood pressure", k=2)
    assert "Hypertension" in hits[0]["source"]


def test_tags():
    f = dict(name="Test chicken", calories=100, protein=20, carbs=1, fat=2, fiber=0, sugar=0, sodium=900,
             calcium=0, iron=0, source="Home-cooked")
    tags = food_tags(f)
    assert "non vegetarian" in tags and "high protein" in tags and any("high sodium" in t for t in tags)


def test_profile_log_and_tools():
    r = client.post("/api/profile", json=PROFILE)
    assert r.status_code == 200 and r.json()["targets"]["target_sodium"] == 1500
    tools = {t.name: t for t in build_tools("t1")}
    roti = search_foods_impl("roti", limit=1)[0]
    out = tools["log_food"].invoke({"food_id": roti["id"], "quantity": 2, "meal": "lunch"})
    assert out.startswith("Logged 2")
    today = client.get("/api/today", params={"user_id": "t1"}).json()
    assert today["entries"] and today["consumed"]["calories"] > 0
    assert "hypertension" in tools["get_my_profile"].invoke({})


def test_coach_fallback_without_key():
    res = ask_coach("t1", "what should I eat for anemia?")
    assert res["model"].startswith("fallback")
    assert "Anemia" in res["answer"]


def test_status_and_frontend():
    s = client.get("/api/status").json()
    assert s["framework"] == "LangGraph" and s["agentic"] is False
    assert "AI Coach" in client.get("/").text
