"""The processed Indian food dataset (built by pipeline/build_dataset.py), loaded into memory.

All nutrient values are per 100 g. ``serving_g`` / ``serving_label`` give a typical household portion.
"""
import csv
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path(os.getenv("FOOD_DATA_DIR") or ROOT / "data")
PROCESSED = DATA_DIR / "processed" / "indian_foods.csv"

NUTRIENTS = ["calories", "protein", "carbs", "fat", "fiber", "sugar", "sodium", "calcium", "iron"]
DIET_RANK = {"vegan": 0, "vegetarian": 1, "eggetarian": 2, "non_vegetarian": 3}


def _ensure_dataset():
    if PROCESSED.exists():
        return
    sys.path.insert(0, str(ROOT))
    from pipeline.build_dataset import build  # noqa: PLC0415

    build()


def _num(v):
    try:
        return round(float(v), 2) if v not in ("", None) else None
    except ValueError:
        return None


def load() -> list[dict]:
    _ensure_dataset()
    out = []
    with open(PROCESSED, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            f = dict(r)
            f["id"] = int(r["id"])
            for k in NUTRIENTS + ["sat_fat", "vitamin_c", "folate", "serving_g", "protein_per_100kcal"]:
                f[k] = _num(r.get(k))
            for k in NUTRIENTS:
                f[k] = f[k] or 0.0
            for k in ("jain_friendly", "contains_gluten", "high_fat", "high_sugar", "high_salt"):
                f[k] = r.get(k) == "True"
            f["meal_slots"] = [s for s in r["meal_slots"].split("|") if s]
            f["tags"] = [t for t in r["tags"].split("|") if t]
            out.append(f)
    return out


FOODS = load()
FOODS_BY_ID = {f["id"]: f for f in FOODS}


def diet_ok(food: dict, diet: str) -> bool:
    """diet: vegan, vegetarian, eggetarian, non_vegetarian or jain."""
    if diet == "jain":
        return food["jain_friendly"]
    return DIET_RANK.get(food["diet"], 3) <= DIET_RANK.get(diet, 3)


def nutrients_for(food: dict, grams: float) -> dict:
    return {k: round(food[k] * grams / 100, 1) for k in NUTRIENTS}


def public(food: dict) -> dict:
    keep = ("id", "name", "source", "brand", "food_group", "region", "diet", "serving_g", "serving_label",
            "gi_band", "tags", "high_fat", "high_sugar", "high_salt", *NUTRIENTS)
    return {k: food.get(k) for k in keep}


def _words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if len(w) > 4 and w.endswith("es"):
            w = w[:-2]
        elif len(w) > 3 and w.endswith("s"):
            w = w[:-1]
        out.append(w)
    return out


def name_search(query: str, limit: int = 25) -> list[dict]:
    """Foods whose name contains every word of the query (prefix match), home-cooked and short names first."""
    words = _words(query)
    if not words:
        return []
    hits = [f for f in FOODS if all(re.search(rf"\b{re.escape(w)}", f["name"], re.I) for w in words)]
    q = " ".join(words)

    def rank(f):
        name = f["name"].lower()
        parts = re.split(r"[^a-z]+", name)
        return (name != q and q not in re.split(r"[/(),]", name),   # exact name or alias like "Chapati/Roti"
                not name.startswith(q), parts[-1] != words[-1] and not name.startswith(q),
                f["source"] != "Home-cooked", "soup" in name, len(name))
    hits.sort(key=rank)
    return hits[:limit]
