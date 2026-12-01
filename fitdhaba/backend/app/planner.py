"""Personalised Indian meal planner.

Builds 1-7 day plans from the processed food dataset and the user's targets:

* each meal is a real Indian combination: breakfast dish (+ curd/fruit/drink), lunch and dinner as
  staple + protein dish + sabzi (+ raita/salad), snacks;
* portions are household measures (1 roti = 40 g, 1 katori = 150 g ...) scaled so each meal hits its share
  of the daily calorie target;
* diet (vegan / vegetarian / eggetarian / non-vegetarian / Jain), health conditions (gluten for celiac,
  sodium for hypertension / heart / kidney, sugar and glycaemic band for diabetes / PCOS, beans for IBS),
  regional cuisine, liked and avoided foods all filter or re-rank the choices;
* a protein top-up step adds paneer / curd / sprouts / eggs / fish when the day falls short;
* "history" mode builds preferences from what the user actually logs (favourite foods, and nutrients they
  keep missing or overshooting).
"""
import random
import re

from .foods import FOODS, FOODS_BY_ID, NUTRIENTS, diet_ok, nutrients_for

MEAL_SHARES = {"breakfast": 0.25, "lunch": 0.33, "snack": 0.10, "dinner": 0.27}
MEAL_SETS = {3: ["breakfast", "lunch", "dinner"], 4: ["breakfast", "lunch", "snack", "dinner"],
             5: ["breakfast", "snack", "lunch", "snack", "dinner"]}
LAYOUT = {"breakfast": ["breakfast", "accompaniment"], "lunch": ["staple", "main", "side", "accompaniment"],
          "dinner": ["staple", "main", "side"], "snack": ["snack"]}

NOT_A_DISH = re.compile(r"powder|masala\)|garam masala|consomme|stock\b|essence|paste\b|ghee\b|butter\b|oil\b|"
                        r"dough|batter|seasoning|gravy\b|infant|shishu|premix|baghar|tadka|filling|icing", re.I)
FRIED = re.compile(r"pakora|pakoda|samosa|kachori|poori|puri\b|bhatura|fried|crispy|namak paras|kofta|chips", re.I)
BEANS = re.compile(r"rajma|rajmah|chole|channa|chana|chaane|chane|lobia|kabuli|urad|soya|bean|cabbage|"
                   r"onion|garlic", re.I)
STAPLE_WORDS = re.compile(r"\b(roti|chapati|phulka|paratha|parantha|pulao|rice|khichdi|khichri|makki|bajra|jowar|"
                          r"ragi|missi|paushtik|millet|quinoa|bhakri|naan|kulcha|dosa|appam|thepla)", re.I)
ACCOMPANIMENT = re.compile(r"\b(?:raita|curd|dahi|yogurt|salad|kachumber|buttermilk|chaas|chhaach|lassi|fruit|"
                           r"tea\b|chai|coffee|milk\b|sprout|kehwa|smoothie|coconut water)", re.I)
PROTEIN_RICH = re.compile(r"paneer|tofu|soya|nutrinugget|curd|dahi|yogurt|hung|sprout|moong|chana|channa|rajma|"
                          r"\begg|omelette|omlet|anda|chicken|fish|machli|prawn|mutton|keema|dal|besan|cheela|"
                          r"chilla|raita|lassi|buttermilk|milk|tikka|kebab", re.I)
LOW_GI_STAPLE = re.compile(r"bajra|jowar|ragi|millet|methi|paushtik|soya roti|missi|oats|daliya|quinoa|brown", re.I)

CONDITION_NOTES = {
    "diabetes": "Low-glycaemic staples (millets, whole wheat), high-sugar foods removed, carbs paired with protein.",
    "prediabetes": "Low-glycaemic staples and very little added sugar.",
    "pcos": "Moderate carbs, higher protein, sweets and refined flour removed.",
    "hypertension": "Every dish fits a 1,500 mg sodium day; pickles, papad and salty snacks removed.",
    "heart_disease": "Low sodium and low saturated fat dishes.",
    "high_cholesterol": "Lower-fat dishes with pulses, oats and vegetables.",
    "kidney_disease": "Moderate protein and low sodium. Check potassium and phosphorus limits with your doctor.",
    "celiac": "No wheat, barley or rye: rice, millets, besan and dals instead of roti and bread.",
    "ibs": "Beans, onion- and garlic-heavy and cabbage dishes reduced.",
    "anemia": "Iron-rich foods (greens, dals, sprouts, poha) ranked higher; add lemon or amla for absorption.",
    "thyroid": "Balanced plate with adequate protein; iodised salt in normal amounts.",
    "fatty_liver": "Low sugar and lower fat dishes.",
    "pregnancy": "Extra calories and protein, iron and calcium rich foods. Follow your obstetrician's advice.",
}


def _prefs_lists(text) -> list[str]:
    if isinstance(text, list):
        return [str(t).strip().lower() for t in text if str(t).strip()]
    return [t.strip().lower() for t in re.split(r"[,;\n]", text or "") if t.strip()]


class Context:
    def __init__(self, targets: dict, prefs: dict):
        self.targets = targets
        self.diet = prefs.get("diet") or "vegetarian"
        self.conditions = set(prefs.get("conditions") or [])
        self.goal = prefs.get("goal") or "maintain"
        self.regions = [r.lower() for r in prefs.get("cuisine") or []]
        self.likes = _prefs_lists(prefs.get("likes"))
        self.avoid = _prefs_lists(prefs.get("avoid")) + _prefs_lists(prefs.get("allergies"))
        self.focus = set(prefs.get("focus") or [])          # high_protein, low_carb, high_fibre
        self.sodium_per_kcal = targets["sodium"] / max(targets["calories"], 1)
        self.favourites = {int(i) for i in prefs.get("favourite_ids") or []}


def _allowed(f: dict, ctx: Context) -> bool:
    name = f["name"]
    if not diet_ok(f, ctx.diet) or NOT_A_DISH.search(name):
        return False
    if f["food_group"] in ("Sauces & Condiments", "Biscuits & Bakery"):
        return False
    if any(a in name.lower() or a in (f.get("ingredients") or "").lower() for a in ctx.avoid):
        return False
    c = ctx.conditions
    if "celiac" in c and f["contains_gluten"]:
        return False
    if "ibs" in c and BEANS.search(name):
        return False
    if c & {"diabetes", "prediabetes", "pcos", "fatty_liver"} and (f["high_sugar"] or f["sugar"] > 8):
        return False
    if c & {"hypertension", "heart_disease", "kidney_disease"}:
        if f["high_salt"] or (f["sodium"] / max(f["calories"], 1)) > ctx.sodium_per_kcal:
            return False
    elif f["sodium"] / max(f["calories"], 1) > ctx.sodium_per_kcal * 1.5:
        return False
    if f["high_sugar"] or f["food_group"] == "Sweets & Desserts":
        return False
    if c & {"heart_disease", "high_cholesterol"} and f["high_fat"]:
        return False
    if "kidney_disease" in c and f["protein"] > 15:
        return False
    return True


def _score(f: dict, ctx: Context) -> float:
    cal = max(f["calories"], 1)
    protein_density = f["protein"] * 4 / cal
    fibre_density = f["fiber"] / cal * 100
    fat_share = f["fat"] * 9 / cal
    s = protein_density * 3 + fibre_density * 0.3 - (0.6 if f["high_fat"] else 0) - max(0.0, fat_share - 0.35) * 4
    if ctx.goal == "weight_loss":
        s += fibre_density * 0.4 + protein_density * 1.5 - (f["fat"] * 9 / cal)
    if ctx.goal in ("muscle_gain", "athletic_performance") or "high_protein" in ctx.focus:
        s += protein_density * 4
    if "low_carb" in ctx.focus:
        s -= f["carbs"] * 4 / cal * 1.5
    if "high_fibre" in ctx.focus:
        s += fibre_density
    c = ctx.conditions
    if c & {"diabetes", "prediabetes", "pcos"}:
        s += {"low": 1.0, "medium": 0.0, "high": -1.5}.get(f["gi_band"], 0)
        if LOW_GI_STAPLE.search(f["name"]):
            s += 0.8
    if c & {"hypertension", "heart_disease", "kidney_disease"}:
        s -= f["sodium"] / 400
    if "anemia" in c or "pregnancy" in c:
        s += f["iron"] / cal * 60
    if ctx.regions and f["region"].lower() in ctx.regions:
        s += 1.2
    name = f["name"].lower()
    if any(like in name for like in ctx.likes):
        s += 2.5
    if f["id"] in ctx.favourites:
        s += 2.0
    if f["source"] == "Packaged":
        s -= 1.0  # prefer home cooking
    return s


def _pool(role: str, ctx: Context) -> list[dict]:
    out = []
    for f in FOODS:
        if not _allowed(f, ctx):
            continue
        slots, name = f["meal_slots"], f["name"]
        if role == "breakfast":
            ok = "breakfast" in slots and f["food_group"] != "Beverages" and f["source"] == "Home-cooked"
        elif role == "staple":
            ok = "staple" in slots and bool(STAPLE_WORDS.search(name)) and f["calories"] >= 80
        elif role == "main":
            ok = "main" in slots and not STAPLE_WORDS.search(name) and not re.search(r"soup|salad|sandwich", name, re.I)
        elif role == "side":
            ok = "side" in slots and not STAPLE_WORDS.search(name) and not ACCOMPANIMENT.search(name)
        elif role == "accompaniment":
            ok = (bool(ACCOMPANIMENT.search(name)) and f["calories"] <= 200 and not f["high_sugar"]
                  and "main" not in slots and "staple" not in slots)
        elif role == "snack":
            ok = ("snack" in slots or "sprout" in name.lower()) and f["calories"] <= 450
        elif role == "booster":
            ok = bool(PROTEIN_RICH.search(name) and f["protein"] * 4 / max(f["calories"], 1) >= 0.2
                      and f["protein"] >= 5 and "dessert" not in slots
                      and not re.search(r"soup|sandwich", name, re.I))
        else:
            ok = False
        if ok and FRIED.search(name):
            ok = False
        if ok and role != "snack" and f["source"] == "Packaged":
            ok = False
        if ok:
            out.append(f)
    return out


def _pick(pool, ctx, rng, used):
    fresh = [f for f in pool if f["id"] not in used] or pool
    if not fresh:
        return None
    ranked = sorted(fresh, key=lambda f: _score(f, ctx), reverse=True)[:12]
    return rng.choices(ranked, weights=[12 - i for i in range(len(ranked))], k=1)[0]


def _portion(f: dict, servings: float, role: str = "") -> float:
    cap = 4.0 if STAPLE_WORDS.search(f["name"]) else (2.0 if role in ("main", "side", "snack") else 3.0)
    return max(0.5, min(cap, round(servings * 2) / 2))


def _item(f: dict, role: str, servings: float) -> dict:
    grams = round(f["serving_g"] * servings)
    return {"food_id": f["id"], "name": f["name"], "role": role, "servings": servings,
            "measure": f["serving_label"], "grams": grams, **nutrients_for(f, grams)}


def _retotal(meal: dict):
    meal["totals"] = {k: round(sum(i[k] for i in meal["items"]), 1) for k in NUTRIENTS}


def _meal(name: str, budget: float, pools, ctx, rng, used) -> dict:
    chosen = []
    for role in LAYOUT[name]:
        f = _pick(pools[role], ctx, rng, used)
        if f:
            used.add(f["id"])
            chosen.append((role, f))
    weights = {"staple": 0.8, "main": 1.3, "side": 0.9, "breakfast": 1.0, "snack": 1.0}
    fixed = sum(f["calories"] * f["serving_g"] / 100 for r, f in chosen if r == "accompaniment")
    base = sum(f["calories"] * f["serving_g"] / 100 * weights.get(r, 1) for r, f in chosen if r != "accompaniment")
    factor = max(budget - fixed, budget * 0.5) / max(base, 1)
    items = [_item(f, r, 1.0 if r == "accompaniment" else _portion(f, factor * weights.get(r, 1), r))
             for r, f in chosen]
    meal = {"meal": name, "target_calories": round(budget), "items": items}
    _retotal(meal)
    return meal


def _day_totals(meals):
    return {k: round(sum(m["totals"][k] for m in meals), 1) for k in NUTRIENTS}


def _balance_day(meals, ctx, pools, rng, used):
    """Top up protein, then rescale staples/sides so the day lands near the calorie target."""
    t = ctx.targets
    order = [m for m in meals if m["meal"] == "snack"] + [m for m in meals if m["meal"] == "breakfast"] + \
            [m for m in meals if m["meal"] in ("dinner", "lunch")]
    for meal in order[:3]:
        gap = t["protein"] * 0.9 - _day_totals(meals)["protein"]
        if gap < 8 or not pools["booster"]:
            break
        f = _pick(pools["booster"], ctx, rng, used)
        used.add(f["id"])
        per_serving = f["protein"] * f["serving_g"] / 100
        servings = min(gap / max(per_serving, 1), 250 / max(f["calories"] * f["serving_g"] / 100, 1), 2.0)
        meal["items"].append(_item(f, "protein boost", max(0.5, round(servings * 2) / 2)))
        _retotal(meal)
    _fit_calories(meals, t)
    # Fat: swap the fattiest dish for a leaner one from the same role, then re-fit calories.
    for _ in range(6):
        if _day_totals(meals)["fat"] <= t["fat"] * 1.15:
            break
        candidates = [(m, i, it) for m in meals for i, it in enumerate(m["items"])
                      if it["role"] in pools and it["fat"] > 3]
        if not candidates:
            break
        m, i, it = max(candidates, key=lambda c: c[2]["fat"])
        today_ids = {x["food_id"] for mm in meals for x in mm["items"]}
        lean = [f for f in pools[it["role"]] if f["fat"] * 9 / max(f["calories"], 1) < 0.3 and f["id"] not in today_ids]
        if not lean:
            break
        f = _pick(lean, ctx, rng, used)
        used.add(f["id"])
        servings = _portion(f, it["calories"] / max(f["calories"] * f["serving_g"] / 100, 1), it["role"])
        m["items"][i] = _item(f, it["role"], servings)
        _retotal(m)
        _fit_calories(meals, t)


def _fit_calories(meals, t):
    scalable_roles = ("staple", "side", "breakfast", "snack", "main")
    for _ in range(4):
        day = _day_totals(meals)["calories"]
        scalable = sum(i["calories"] for m in meals for i in m["items"] if i["role"] in scalable_roles)
        if abs(day - t["calories"]) <= t["calories"] * 0.06 or not scalable:
            break
        factor = max(0.3, 1 + (t["calories"] - day) / scalable)
        for m in meals:
            for i, it in enumerate(m["items"]):
                if it["role"] in scalable_roles:
                    f = FOODS_BY_ID[it["food_id"]]
                    m["items"][i] = _item(f, it["role"], _portion(f, it["servings"] * factor, it["role"]))
            _retotal(m)


def generate_plan(targets: dict, prefs: dict, days: int = 1, meals_per_day: int = 4,
                  seed: int | None = None) -> dict:
    days = max(1, min(int(days or 1), 7))
    meals_per_day = int(meals_per_day) if int(meals_per_day or 4) in MEAL_SETS else 4
    ctx = Context(targets, prefs)
    seed = seed if seed is not None else random.randrange(1, 10**6)
    rng = random.Random(seed)
    pools = {r: _pool(r, ctx) for r in ("breakfast", "staple", "main", "side", "accompaniment", "snack", "booster")}
    names = MEAL_SETS[meals_per_day]
    shares = [MEAL_SHARES[n] for n in names]
    out_days, used = [], set()
    for d in range(days):
        if len(used) > 45:
            used = set(list(used)[-25:])
        meals = [_meal(n, targets["calories"] * s / sum(shares), pools, ctx, rng, used) for n, s in zip(names, shares)]
        _balance_day(meals, ctx, pools, rng, used)
        out_days.append({"day": d + 1, "meals": meals, "totals": _day_totals(meals)})
    return {
        "seed": seed, "days": out_days,
        "targets": {k: targets[k] for k in ("calories", "protein", "carbs", "fat", "fiber", "sodium", "sugar")},
        "preferences": {"diet": ctx.diet, "conditions": sorted(ctx.conditions), "goal": ctx.goal,
                        "cuisine": ctx.regions, "likes": ctx.likes, "avoid": ctx.avoid, "focus": sorted(ctx.focus),
                        "days": days, "meals_per_day": meals_per_day},
        "condition_notes": [CONDITION_NOTES[c] for c in sorted(ctx.conditions) if c in CONDITION_NOTES],
        "pool_sizes": {k: len(v) for k, v in pools.items()},
    }


def history_preferences(logs: list[dict], targets: dict) -> dict:
    """Turn the last weeks of logs into planner preferences: favourite foods and nutrient focus."""
    from collections import Counter, defaultdict

    counts = Counter(log["food_id"] for log in logs)
    favourites = [fid for fid, n in counts.most_common(15) if n >= 2 and fid in FOODS_BY_ID
                  and FOODS_BY_ID[fid]["food_group"] not in ("Sweets & Desserts", "Biscuits & Bakery")
                  and not FOODS_BY_ID[fid]["high_salt"]]
    per_day = defaultdict(lambda: {k: 0.0 for k in NUTRIENTS})
    for log in logs:
        for k in NUTRIENTS:
            per_day[log["day"]][k] += log.get(k) or 0
    insights, focus = [], []
    if per_day:
        n = len(per_day)
        avg = {k: sum(d[k] for d in per_day.values()) / n for k in NUTRIENTS}
        insights.append(f"Based on {n} logged day(s) and {len(logs)} entries.")
        if avg["protein"] < targets["protein"] * 0.8:
            focus.append("high_protein")
            insights.append(f"You average {round(avg['protein'])} g protein vs a {targets['protein']} g target, "
                            "so this plan leans on protein-rich dishes.")
        if avg["fiber"] < targets["fiber"] * 0.7:
            focus.append("high_fibre")
            insights.append(f"Fibre averages {round(avg['fiber'])} g vs {targets['fiber']} g, so more dals, "
                            "millets and vegetables.")
        if avg["carbs"] > targets["carbs"] * 1.15:
            focus.append("low_carb")
            insights.append(f"Carbs average {round(avg['carbs'])} g vs {targets['carbs']} g, so staple portions "
                            "are smaller.")
        if avg["sodium"] > targets["sodium"]:
            insights.append(f"Sodium averages {round(avg['sodium'])} mg vs a {targets['sodium']} mg limit, so salty "
                            "items are left out.")
    likes = [FOODS_BY_ID[i]["name"] for i in favourites[:4]]
    if likes:
        insights.append("Includes foods you eat often: " + ", ".join(likes) + ".")
    return {"favourite_ids": favourites, "focus": focus, "insights": insights}


def plan_text(plan: dict, max_days: int = 7) -> str:
    lines = []
    for day in plan["days"][:max_days]:
        t = day["totals"]
        lines.append(f"Day {day['day']} ({round(t['calories'])} kcal, protein {round(t['protein'])} g, "
                     f"carbs {round(t['carbs'])} g, sodium {round(t['sodium'])} mg):")
        for m in day["meals"]:
            items = ", ".join(f"{i['name']} {i['grams']} g ({i['servings']:g} x {i['measure']}) [id {i['food_id']}]"
                              for i in m["items"])
            lines.append(f"  {m['meal'].title()} ~{round(m['totals']['calories'])} kcal: {items}")
    t = plan["targets"]
    lines.append(f"Daily targets: {t['calories']} kcal, protein {t['protein']} g, carbs {t['carbs']} g, "
                 f"fat {t['fat']} g, sodium under {t['sodium']} mg.")
    return "\n".join(lines)


NOTES_PROMPT = """You are FitDhaba's nutrition coach. Write short notes for this Indian meal plan.
User: {profile}
{request}
Retrieved guidance (RAG):
{context}

Plan:
{plan}

Write 4-6 markdown bullet points: why this plan fits their goal, diet and health conditions (cite numbers
from the plan vs targets), one practical prep tip, and specific swaps if protein, sodium or calories are off.
Use Indian food names. No preamble."""


def plan_notes(plan: dict, profile_text: str, request: str = "") -> tuple[str, str]:
    from .llm import LLMS, invoke_with_fallback, text_of
    from .rag import get_rag

    p = plan["preferences"]
    d, t = plan["days"][0]["totals"], plan["targets"]
    fallback = [f"- Day 1 comes to {round(d['calories'])} kcal (target {t['calories']}) with "
                f"{round(d['protein'])} g protein (target {t['protein']} g)."]
    fallback += [f"- {n}" for n in plan["condition_notes"]]
    fallback.append("- Portions use household measures: 1 roti = 40 g, 1 katori = 150 g, 1 glass = 200 ml.")
    if not LLMS:
        return "\n".join(fallback), "template"
    query = f"meal plan {p['goal'].replace('_', ' ')} {' '.join(p['conditions'])} {p['diet']}"
    hits = get_rag().knowledge.search(query, k=3)
    try:
        model, msg = invoke_with_fallback(lambda llm: llm, NOTES_PROMPT.format(
            profile=profile_text, request=f"They asked for: {request}" if request else "",
            context="\n".join(f"[{h['source']}] {h['text']}" for h in hits), plan=plan_text(plan, 2)))
        return text_of(msg).strip(), f"Gemini ({model})"
    except Exception:
        return "\n".join(fallback), "template"
