"""Personalised Indian meal planner.

Builds 1-7 day plans from the food database, tailored to the user's profile:

* calories per meal come from the daily target (goal-adjusted TDEE) split across the chosen meals,
* every meal is a real Indian combination (e.g. roti + dal + sabzi + raita for lunch, poha + chaas for
  breakfast), with servings scaled so the meal hits its calorie budget,
* the health condition filters and re-ranks foods (sodium caps for hypertension / heart / kidney, sugar
  and refined-carb limits for diabetes and PCOS, no wheat for celiac, no beans for IBS, iron for anemia),
* the goal re-ranks foods (protein per calorie for muscle gain and weight loss, fibre for weight loss),
* preferences: vegetarian / eggetarian / non-vegetarian, foods to avoid, foods the user likes.

The plan is deterministic for a given seed, so "regenerate" gives a new variety while the same request
gives the same plan. The AI coach (Gemini) adds a short explanation on top (see ``plan_notes``).
"""
import random
import re

from .foods_data import FOODS, FOODS_BY_ID
from .rag import NON_VEG

# --- Food pools by role --------------------------------------------------------------------------

DESSERT = re.compile(r"kheer|halwa|ladoo|laddu|burfi|barfi|cake|pastry|ice cream|souffle|pudding|mousse|custard|"
                     r"tart|\bpie\b|cookie|biscuit|meringue|pavlova|jalebi|gulab|rasgulla|chikki|brittle|sauce|"
                     r"chutney|pickle|achaar|stock\b|ghujia|shahi tukre|eclair|sweet|meetha|fudge|toffee|jam\b|"
                     r"cream\b|whip|delight|frosty|kulfi|sherbet|squash|syrup|cooler|dressing|mayonnaise", re.I)
FRIED = re.compile(r"pakora|pakoda|samosa|kachori|poori|puri\b|bhatura|vada|cutlet|fritter|kofta|chips|namak paras|"
                   r"fried|crispy|tikki|mathri|bonda", re.I)
WHEAT = re.compile(r"roti|chapati|phulka|paratha|parantha|poori|naan|kulcha|bread|sandwich|toast|upma|suji|sooji|"
                   r"rava|semolina|daliya|dalia|porridge|vermicelli|semiya|seviyan|pasta|spaghetti|macaroni|noodle|"
                   r"chowmein|pizza|biscuit|cake|samosa|kachori|wheat|maida|atta|burger|bhatura|pie\b|patties|"
                   r"pancake|dhokli|puff", re.I)
BEANS = re.compile(r"rajma|rajmah|chole|channa|chana|chaane|chane|lobia|kabuli|black gram|urad|soya|bean", re.I)

ROLES = {
    "breakfast": re.compile(r"poha|aval|chiwda|upma|idli|dosa|uttapam|cheela|chilla|daliya|dalia|porridge|oats|"
                            r"omelette|omlet|poached egg|boiled egg|scrambled|egg sandwich|paratha|parantha|"
                            r"dhokla|sprouts upma|sprouted moong poha|besan|vegetable sandwich|paneer.*sandwich|"
                            r"khichdi|pongal|thepla|appam|puttu|muesli|cornflakes", re.I),
    "staple": re.compile(r"chapati|roti\b|phulka|methi parantha|mooli ka parantha|plain pulao|jeera|zeera|"
                         r"plain rice|boiled rice|steamed rice|brown rice|khichdi|makki ki roti|bajra|jowar|ragi|"
                         r"paushtik roti|soya roti|missi roti|curd rice|lemon rice|vegetable pulao|peas pulao|"
                         r"matar pulao|sprouted moong pulao|millet|quinoa", re.I),
    "protein": re.compile(r"\bdal\b|dal |\bdhal|sambar|rasam|kadhi|rajma|rajmah|chole|channa|chana|lobia|masoor|"
                          r"moong|urad|arhar|toor|paneer|tofu|soya|nutrinugget|chicken|fish|machli|prawn|jhinga|"
                          r"egg curry|anda|mutton|keema|kebab|tikka|dhansak", re.I),
    "veg": re.compile(r"sabzi|subzi|aloo|matar|palak|saag|bhindi|okra|gobhi|cauliflower|cabbage|pattagobhi|"
                      r"baingan|brinjal|bhartha|lauki|ghiya|tori|karela|capsicum|shimla|beans foogath|foogath|"
                      r"thoran|poriyal|jalfrezi|mixed vegetable|vegetable curry|mushroom|methi|tinda|kaddu|"
                      r"pumpkin|arbi|kathal|carrot|gajar|beetroot|stew|avial|baked vegetables", re.I),
    "side": re.compile(r"raita|salad|curd\b|dahi\b|buttermilk|chaas|chhaach|sprouts|kachumber", re.I),
    "snack": re.compile(r"sprout|chaat|chat\b|dhokla|makhana|roasted|fruit salad|buttermilk|chaas|lassi|soup|"
                        r"raita|idli|corn|peanut chaat|bhel|murmure|puffed|khakhra|yogurt|curd|fruit|"
                        r"tea\b|chai|coffee|jal jeera|nimbu|lemonade|coconut water|kehwa", re.I),
    "drink": re.compile(r"\btea\b|chai|coffee|milk\b|buttermilk|chaas|lassi|kehwa|jal jeera|nimbu|smoothie", re.I),
}

# Match whole words only ("classic" must not match "lassi").
ROLES = {role: re.compile(rf"\b(?:{pat.pattern})", re.I) for role, pat in ROLES.items()}
# Breads, rice and breakfast dishes are never the "protein" or "veg" part of a thali.
STARCHY = re.compile(r"\b(?:roti|chapati|paratha|parantha|poori|naan|pulao|rice|biryani|khichdi|khichri|dosa|"
                     r"idli|uttapam|chilla|cheela|upma|poha|bread|sandwich|pancake|porridge|daliya|pizza|pasta)", re.I)
NOT_A_DISH = re.compile(r"powder|masala\)|garam masala|chaat masala|consomme|stock\b|essence|paste\b|"
                        r"ghee|butter\b|oil\b|dough|batter|seasoning|gravy\b|infant|shishu|baby food|premix", re.I)
SOUP = re.compile(r"\bsoup\b|consomme|broth|shorba", re.I)

MEAL_LAYOUT = {  # meal -> list of roles (one item each); share of daily calories
    "breakfast": (["breakfast", "side", "drink"], 0.25),
    "lunch": (["staple", "protein", "veg", "side"], 0.35),
    "snack": (["snack"], 0.10),
    "dinner": (["staple", "protein", "veg"], 0.30),
}
MEAL_SETS = {
    3: ["breakfast", "lunch", "dinner"],
    4: ["breakfast", "lunch", "snack", "dinner"],
    5: ["breakfast", "snack", "lunch", "snack", "dinner"],
}

NON_VEG_NO_EGG = re.compile(r"chicken|mutton|lamb|meat|keema|kheema|fish|prawn|shrimp|crab|liver|pork|bacon|ham|"
                            r"beef|tuna|salmon|sardine|mackerel|murgh|gosht|machli|jhinga|boti|kebab", re.I)


def _diet_ok(name: str, diet: str) -> bool:
    if diet == "non_vegetarian":
        return True
    if diet == "eggetarian":
        return not NON_VEG_NO_EGG.search(name)
    return not NON_VEG.search(name)


def _condition_ok(f: dict, condition: str) -> bool:
    name = f["name"]
    if condition == "celiac" and WHEAT.search(name):
        return False
    if condition == "ibs" and BEANS.search(name):
        return False
    if condition in ("hypertension", "heart_disease", "kidney_disease") and f["sodium"] > 450:
        return False
    if condition in ("diabetes", "pcos") and f["sugar"] > 8:
        return False
    if condition == "kidney_disease" and f["protein"] > 15:
        return False
    if condition == "heart_disease" and f["fat"] * 9 > f["calories"] * 0.55:
        return False
    return True


def _score(f: dict, goal: str, condition: str, likes: list[str]) -> float:
    cal = max(f["calories"], 1)
    protein_density = f["protein"] * 4 / cal          # share of calories from protein
    fiber_density = f["fiber"] / cal * 100
    score = protein_density * 3 + fiber_density * 0.3
    if goal in ("weight_loss",):
        score += fiber_density * 0.4 - (f["fat"] * 9 / cal) * 1.0
    if goal in ("muscle_gain", "athletic_performance"):
        score += protein_density * 3
    if condition in ("diabetes", "pcos"):
        score += -(f["carbs"] * 4 / cal) * 1.2 - f["sugar"] * 0.05 + fiber_density * 0.3
        if re.search(r"plain rice|pulao|biryani|white", f["name"], re.I):
            score -= 1.0
        if re.search(r"bajra|jowar|ragi|millet|methi|paushtik|soya roti|missi|oats|daliya|sprout", f["name"], re.I):
            score += 0.8
    if condition in ("hypertension", "heart_disease", "kidney_disease"):
        score -= f["sodium"] / 500
    if condition == "anemia":
        score += f["iron"] / cal * 100 * 0.6
        if re.search(r"palak|spinach|saag|methi|rajma|chana|channa|sprout|poha|beetroot|til|sesame", f["name"], re.I):
            score += 0.6
    if condition == "thyroid":
        score += min(f["protein"], 15) * 0.02
    lname = f["name"].lower()
    if any(like in lname for like in likes):
        score += 2.5
    return score


def _pool(role: str, diet: str, condition: str, avoid: list[str], sodium_per_kcal: float) -> list[dict]:
    pattern = ROLES[role]
    out = []
    for f in FOODS:
        name = f["name"]
        if f["source"] != "Home-cooked" or not pattern.search(name):
            continue
        if DESSERT.search(name) or NOT_A_DISH.search(name) or (role != "snack" and FRIED.search(name)):
            continue
        if SOUP.search(name) and role not in ("snack",):
            continue
        if role in ("protein", "veg", "side") and STARCHY.search(name):
            continue
        if f["sodium"] > 1500:  # dataset outliers (spice mixes, pickles)
            continue
        # Keep the day under the sodium cap: each food's sodium per kcal must fit the daily budget
        # (strictly for sodium-sensitive conditions, with headroom otherwise).
        strict = condition in ("hypertension", "heart_disease", "kidney_disease")
        if f["sodium"] / max(f["calories"], 1) > sodium_per_kcal * (0.9 if strict else 1.4):
            continue
        if role == "drink" and (f["calories"] > 200 or ROLES["protein"].search(name) or ROLES["veg"].search(name)):
            continue
        if role != "drink" and f["calories"] < 25:  # stocks, plain tea: not a dish
            continue
        if f["calories"] > 450:  # deep-fried / very dense outliers in the dataset
            continue
        if role == "staple" and f["calories"] < 80:
            continue
        if not _diet_ok(name, diet) or not _condition_ok(f, condition):
            continue
        if any(a and a in name.lower() for a in avoid):
            continue
        out.append(f)
    return out


BOOST_WORDS = re.compile(r"paneer|tofu|soya|nutrinugget|curd|dahi|yogurt|hung|sprout|moong|chana|channa|rajma|"
                         r"egg|omelette|omlet|anda|chicken|fish|machli|prawn|mutton|keema|dal|besan|cheela|chilla|"
                         r"raita|lassi|buttermilk|milk|tikka|kebab", re.I)


def _protein_boosters(diet: str, condition: str, avoid: list[str], sodium_per_kcal: float) -> list[dict]:
    if condition == "kidney_disease":  # protein is restricted, never boost
        return []
    out = []
    for f in FOODS:
        name, cal = f["name"], max(f["calories"], 1)
        if f["source"] != "Home-cooked" or not BOOST_WORDS.search(name):
            continue
        if DESSERT.search(name) or NOT_A_DISH.search(name) or FRIED.search(name) or SOUP.search(name):
            continue
        if f["protein"] * 4 / cal < 0.22 or f["protein"] < 5 or not 40 <= cal <= 400:
            continue
        if f["sodium"] / cal > sodium_per_kcal * (0.9 if condition in ("hypertension", "heart_disease") else 1.8):
            continue
        if not _diet_ok(name, diet) or not _condition_ok(f, condition) or any(a in name.lower() for a in avoid):
            continue
        out.append(f)
    return out


def _pick(pool: list[dict], rng: random.Random, used: set[int], goal: str, condition: str, likes: list[str]):
    """Weighted random choice among the best-scoring foods not used yet in this plan."""
    fresh = [f for f in pool if f["id"] not in used] or pool
    if not fresh:
        return None
    ranked = sorted(fresh, key=lambda f: _score(f, goal, condition, likes), reverse=True)[:12]
    weights = [12 - i for i in range(len(ranked))]
    return rng.choices(ranked, weights=weights, k=1)[0]


def _round_qty(q: float) -> float:
    return max(0.5, min(3.0, round(q * 2) / 2))


NUTRIENTS = ("calories", "protein", "carbs", "fat", "fiber", "sugar", "sodium", "calcium", "iron")


def _meal(meal: str, budget: float, pools: dict, rng, used, goal, condition, likes) -> dict:
    roles, _ = MEAL_LAYOUT[meal]
    items = []
    for role in roles:
        food = _pick(pools[role], rng, used, goal, condition, likes)
        if food:
            used.add(food["id"])
            items.append({"role": role, "food": food})
    # If the meal can't reach its budget even at 3 servings each, add one more item to fill the gap.
    reachable = sum(i["food"]["calories"] * (1 if i["role"] in ("drink", "side") else 3) for i in items)
    if reachable < budget * 0.85:
        extra_role = "side" if meal in ("lunch", "dinner") else ("snack" if meal == "snack" else "breakfast")
        food = _pick([f for f in pools[extra_role] if f["calories"] >= 60], rng, used, goal, condition, likes)
        if food:
            used.add(food["id"])
            items.append({"role": extra_role if extra_role != "side" else "extra", "food": food})
    # Protein dishes get a bigger share of the plate than staples.
    weight = {"staple": 0.7, "protein": 1.5, "breakfast": 1.0, "veg": 1.0, "extra": 1.0, "snack": 1.0}
    base = sum(i["food"]["calories"] * weight.get(i["role"], 1.0) for i in items
               if i["role"] not in ("drink", "side")) or 1
    fixed = sum(i["food"]["calories"] for i in items if i["role"] in ("drink", "side"))
    factor = max(budget - fixed, budget * 0.5) / base
    out_items = []
    for it in items:
        qty = 1.0 if it["role"] in ("drink", "side") else _round_qty(factor * weight.get(it["role"], 1.0))
        out_items.append(_item(it["food"], it["role"], qty))
    m = {"meal": meal, "target_calories": round(budget), "items": out_items}
    _retotal(m)
    return m


def _item(f: dict, role: str, qty: float) -> dict:
    return {"food_id": f["id"], "name": f["name"], "role": role, "qty": qty,
            "calories": round(f["calories"] * qty), "protein": round(f["protein"] * qty, 1),
            "carbs": round(f["carbs"] * qty, 1), "fat": round(f["fat"] * qty, 1),
            "sodium": round(f["sodium"] * qty), "iron": round(f["iron"] * qty, 1)}


def _retotal(meal: dict):
    totals = {n: 0.0 for n in NUTRIENTS}
    for it in meal["items"]:
        f = FOODS_BY_ID[it["food_id"]]
        for n in NUTRIENTS:
            totals[n] += f[n] * it["qty"]
    meal["totals"] = {k: round(v, 1) for k, v in totals.items()}


def _day_totals(meals: list[dict]) -> dict:
    return {n: round(sum(m["totals"][n] for m in meals), 1) for n in NUTRIENTS}


def _boost_protein(meals, target_cal, target_protein, boosters, rng, used, goal, condition, likes):
    """Indian home cooking is often protein-light: if the day is well short of the protein target, add
    protein-dense foods (paneer, curd, sprouts, eggs, soya, fish...) and trim staples to keep calories."""
    order = [m for m in meals if m["meal"] == "snack"] + [m for m in meals if m["meal"] == "breakfast"] + \
            [m for m in meals if m["meal"] in ("dinner", "lunch")]
    for meal in order[:3]:
        day = _day_totals(meals)
        gap = target_protein * 0.9 - day["protein"]
        if gap < 8 or not boosters:
            break
        fresh = [f for f in boosters if f["id"] not in used] or boosters
        ranked = sorted(fresh, key=lambda f: f["protein"] / max(f["calories"], 1) * 10 + _score(f, goal, condition, likes),
                        reverse=True)[:10]
        food = rng.choices(ranked, weights=[10 - i for i in range(len(ranked))], k=1)[0]
        used.add(food["id"])
        qty = min(gap / max(food["protein"], 1), 250 / max(food["calories"], 1), 2.0)
        qty = max(0.5, round(qty * 2) / 2)
        meal["items"].append(_item(food, "protein boost", qty))
        _retotal(meal)
    # Scale the other dishes down so the day stays near the calorie target.
    scalable_roles = ("staple", "breakfast", "veg", "extra", "snack")
    for _ in range(4):
        day_kcal = _day_totals(meals)["calories"]
        scalable = sum(it["calories"] for m in meals for it in m["items"] if it["role"] in scalable_roles)
        if day_kcal <= target_cal * 1.05 or not scalable:
            break
        factor = max(0.3, 1 - (day_kcal - target_cal) / scalable)
        for m in meals:
            for it in m["items"]:
                if it["role"] in scalable_roles:
                    it.update(_item(FOODS_BY_ID[it["food_id"]], it["role"], _round_qty(it["qty"] * factor)))
            _retotal(m)


def generate_plan(profile: dict, days: int = 1, meals_per_day: int = 4, diet: str = "vegetarian",
                  avoid: str = "", likes: str = "", seed: int | None = None) -> dict:
    days = max(1, min(int(days), 7))
    meals_per_day = meals_per_day if meals_per_day in MEAL_SETS else 4
    diet = diet if diet in ("vegetarian", "eggetarian", "non_vegetarian") else "vegetarian"
    avoid_l = [a.strip().lower() for a in re.split(r"[,\n]", avoid or "") if a.strip()]
    likes_l = [a.strip().lower() for a in re.split(r"[,\n]", likes or "") if a.strip()]
    goal, condition = profile.get("goal", "general_health"), profile.get("condition", "none")
    seed = seed if seed is not None else random.randrange(1, 10**6)
    rng = random.Random(seed)

    sodium_per_kcal = profile["target_sodium"] / max(profile["target_cal"], 1)
    pools = {role: _pool(role, diet, condition, avoid_l, sodium_per_kcal) for role in ROLES}
    boosters = _protein_boosters(diet, condition, avoid_l, sodium_per_kcal)
    meal_names = MEAL_SETS[meals_per_day]
    shares = [MEAL_LAYOUT[m][1] for m in meal_names]
    total_share = sum(shares)
    target = profile["target_cal"]

    plan_days, used = [], set()
    for d in range(days):
        if d and len(used) > 40:
            used = set(list(used)[-25:])  # allow repeats across a long plan, but not back to back
        meals = [_meal(m, target * s / total_share, pools, rng, used, goal, condition, likes_l)
                 for m, s in zip(meal_names, shares)]
        _boost_protein(meals, target, profile["target_protein"], boosters, rng, used, goal, condition, likes_l)
        plan_days.append({"day": d + 1, "meals": meals, "totals": _day_totals(meals)})

    return {
        "seed": seed,
        "preferences": {"days": days, "meals_per_day": meals_per_day, "diet": diet, "avoid": avoid_l,
                        "likes": likes_l},
        "targets": {k: profile[k] for k in ("target_cal", "target_protein", "target_carb", "target_fat",
                                              "target_sodium", "target_calcium", "target_iron")},
        "profile": {k: profile[k] for k in ("age", "gender", "weight", "height", "activity", "goal", "condition")},
        "days": plan_days,
        "pool_sizes": {role: len(p) for role, p in pools.items()},
    }


def plan_text(plan: dict) -> str:
    """Compact text rendering, used as LLM context and as the agent tool result."""
    lines = []
    for day in plan["days"]:
        lines.append(f"Day {day['day']} (total {round(day['totals']['calories'])} kcal, protein "
                     f"{day['totals']['protein']} g, sodium {round(day['totals']['sodium'])} mg):")
        for meal in day["meals"]:
            items = ", ".join(f"{i['qty']:g} x {i['name']} [id {i['food_id']}]" for i in meal["items"])
            lines.append(f"  {meal['meal'].title()} (~{round(meal['totals']['calories'])} kcal): {items}")
    t = plan["targets"]
    lines.append(f"Daily targets: {t['target_cal']} kcal, protein {t['target_protein']} g, carbs "
                 f"{t['target_carb']} g, fat {t['target_fat']} g, sodium under {t['target_sodium']} mg.")
    return "\n".join(lines)


def template_notes(plan: dict) -> str:
    p, t = plan["profile"], plan["targets"]
    d = plan["days"][0]["totals"]
    notes = [f"Built for your goal ({p['goal'].replace('_', ' ')}) at about {t['target_cal']} kcal a day."]
    if p["condition"] != "none":
        notes.append(f"Foods were filtered and ranked for {p['condition'].replace('_', ' ')}.")
    if d["protein"] < t["target_protein"] * 0.85:
        notes.append(f"Protein comes to about {round(d['protein'])} g against a {t['target_protein']} g target: "
                     "add curd, paneer, sprouts or eggs to close the gap.")
    notes.append("Servings follow the food database (home-cooked dishes per serving). Adjust portions to hunger.")
    return " ".join(notes)


NOTES_PROMPT = """You are FitDhaba's nutrition coach. Write short notes for this Indian meal plan.
Profile: {profile}
Retrieved guidance (RAG):
{context}

Plan:
{plan}

Write 4-6 markdown bullet points: why this plan fits the goal and health condition (cite numbers from the
plan vs targets), one practical prep tip, and specific swaps if protein, sodium or calories are off target.
Use Indian food names. No preamble, no medical claims beyond the guidance, end with nothing else."""


def plan_notes(plan: dict) -> tuple[str, str]:
    """AI-written notes for the plan (Gemini, grounded in the knowledge base). Falls back to a template."""
    from .llm import LLMS, invoke_with_fallback, text_of
    from .rag import get_rag

    if not LLMS:
        return template_notes(plan), "template"
    p = plan["profile"]
    query = f"meal plan {p['goal'].replace('_', ' ')} {p['condition'].replace('_', ' ')}"
    context = "\n".join(f"[{h['source']}] {h['text']}" for h in get_rag().knowledge.search(query, k=3))
    profile = (f"{p['age']} y/o {p['gender']}, {p['weight']} kg, goal {p['goal'].replace('_', ' ')}, "
               f"condition {p['condition'].replace('_', ' ')}, diet {plan['preferences']['diet'].replace('_', ' ')}")
    try:
        model, msg = invoke_with_fallback(lambda llm: llm, NOTES_PROMPT.format(
            profile=profile, context=context, plan=plan_text({**plan, "days": plan["days"][:2]})))
        return text_of(msg).strip(), f"Gemini ({model})"
    except Exception:
        return template_notes(plan), "template"
