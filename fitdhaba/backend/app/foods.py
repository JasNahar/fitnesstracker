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


# Everyday words whose plain dish has a different name in the dataset (IFCT-style names, Hindi aliases).
EVERYDAY = {
    "buttermilk": "Lassi (salted)", "chaas": "Lassi (salted)", "chhach": "Lassi (salted)", "chaach": "Lassi (salted)",
    "tea": "Hot tea (Garam Chai)", "chai": "Hot tea (Garam Chai)", "rice": "Boiled rice (Uble chawal)",
    "chawal": "Boiled rice (Uble chawal)", "egg": "Boiled egg (Ubla anda)", "anda": "Boiled egg (Ubla anda)",
    "omelette": "Plain omelette/omlet", "paratha": "Plain parantha/paratha", "parantha": "Plain parantha/paratha",
    "moong dal": "Whole moong (Moong ki dal)", "masoor dal": "Whole masoor (Masoor ki dal)",
    "urad dal": "Whole urad (Urad ki dal)", "lassi": "Sweet Lassi (Meethi lassi)",
}


def name_search(query: str, limit: int = 25) -> list[dict]:
    """Foods whose name contains every word of the query (prefix match), home-cooked and short names first."""
    words = _words(query)
    if not words:
        return []
    hits = [f for f in FOODS if all(re.search(rf"\b{re.escape(w)}", f["name"], re.I) for w in words)]
    q = " ".join(words)
    pinned = EVERYDAY.get(" ".join(query.lower().split())) or EVERYDAY.get(q)
    if pinned:
        hits = [f for f in FOODS if f["name"] == pinned] + [f for f in hits if f["name"] != pinned]

    def rank(f):
        name = f["name"].lower()
        core = name.split("(")[0].strip()                          # "boiled rice" in "Boiled rice (Uble chawal)"
        core_words = re.findall(r"[a-z]+", core)
        alias = f["source"] == "Home-cooked" and q in [a.strip() for a in re.split(r"[/(),]", name)]
        whole = bool(re.search(rf"\b{re.escape(q)}\b", name))
        return (f["name"] != pinned, name != q and not alias,                            # exact name or alias like "Chapati/Roti"
                not whole,                                          # "egg" before "eggless"
                f["source"] != "Home-cooked",
                not (core_words and core_words[-1] == words[-1]),   # the dish itself: "boiled rice", "egg curry"?
                not re.match(r"(plain|boiled|steamed|cooked|fresh|homemade)\b", core),
                not core.startswith(q), "soup" in name, len(name))
    hits.sort(key=rank)
    return hits[:limit]
