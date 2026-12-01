"""Data access shared by the API routers and the agent's tools."""
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, desc, insert, select, update

from .clock import now, today
from .db import chat_messages, dumps, engine, food_logs, loads, plans, profiles, water, weights, workouts
from .foods import FOODS_BY_ID, NUTRIENTS, nutrients_for
from .nutrition import compute_targets, weeks_to_goal

MEALS = ("breakfast", "lunch", "snack", "dinner")

# MET values from the Compendium of Physical Activities
ACTIVITIES = {
    "walking": 3.5, "brisk_walking": 4.3, "jogging": 7.0, "running": 9.8, "cycling": 7.5, "swimming": 6.0,
    "yoga": 2.5, "strength_training": 5.0, "hiit": 8.0, "skipping": 11.0, "dancing": 5.0, "badminton": 5.5,
    "cricket": 4.8, "football": 7.0, "household_chores": 3.3, "stairs": 8.0, "pilates": 3.0, "sports_other": 6.0,
}


def valid_day(day: str | None) -> str:
    """ISO date for a log entry: today by default, never in the future or more than a year back."""
    if not day:
        return today().isoformat()
    try:
        d = date.fromisoformat(str(day)[:10])
    except ValueError:
        raise HTTPException(422, "Use a date like 2026-12-01.") from None
    if d > today() or d < today() - timedelta(days=366):
        raise HTTPException(422, "The date must be today or within the last year.")
    return d.isoformat()


# --- Profile -------------------------------------------------------------------------------------


def get_profile(uid: int) -> dict:
    with engine.connect() as con:
        row = con.execute(select(profiles).where(profiles.c.user_id == uid)).mappings().first()
    if not row:
        return {"answers": {}, "targets": {}, "settings": {}, "onboarded": False}
    answers, targets = loads(row["answers"], {}), loads(row["targets"], {})
    return {"answers": answers, "targets": targets, "settings": loads(row["settings"], {}),
            "onboarded": bool(row["onboarded"]), "weeks_to_goal": weeks_to_goal(answers, targets) if targets else None}


def save_answers(uid: int, answers: dict) -> dict:
    limits = {"age": (13, 100, "Age must be between 13 and 100."),
              "height_cm": (100, 250, "Height must be between 100 and 250 cm."),
              "weight_kg": (20, 350, "Weight must be between 20 and 350 kg.")}
    for key, (lo, hi, msg) in limits.items():
        try:
            answers[key] = float(answers[key])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, f"Please fill in {key.replace('_', ' ').replace(' cm', '').replace(' kg', '')}.") from None
        if not lo <= answers[key] <= hi:
            raise HTTPException(422, msg)
    if answers.get("target_weight_kg") not in (None, ""):
        try:
            answers["target_weight_kg"] = float(answers["target_weight_kg"])
        except (TypeError, ValueError):
            raise HTTPException(422, "Target weight must be a number.") from None
        if not 20 <= answers["target_weight_kg"] <= 350:
            raise HTTPException(422, "Target weight must be between 20 and 350 kg.")
    targets = compute_targets(answers)
    current = get_profile(uid)
    # The starting weight anchors the progress markers; it only changes when the goal does.
    old = current["answers"] or {}
    same_goal = old.get("target_weight_kg") == answers.get("target_weight_kg") and old.get("goal") == answers.get("goal")
    answers["start_weight_kg"] = old.get("start_weight_kg") if same_goal and old.get("start_weight_kg") else answers["weight_kg"]
    with engine.begin() as con:
        values = {"answers": dumps(answers), "targets": dumps(targets), "onboarded": True}
        if current["answers"] or current["onboarded"]:
            con.execute(update(profiles).where(profiles.c.user_id == uid).values(**values))
        else:
            con.execute(insert(profiles).values(user_id=uid, settings="{}", **values))
    # The onboarding weight becomes the first point on the weight chart.
    if not weight_series(uid):
        add_weight(uid, answers["weight_kg"])
    return get_profile(uid)


def save_settings(uid: int, settings: dict) -> dict:
    current = get_profile(uid)
    merged = {**current["settings"], **settings}
    with engine.begin() as con:
        if current["answers"] or current["onboarded"]:
            con.execute(update(profiles).where(profiles.c.user_id == uid).values(settings=dumps(merged)))
        else:
            con.execute(insert(profiles).values(user_id=uid, answers="{}", targets="{}", settings=dumps(merged),
                                                onboarded=False))
    return merged


def require_targets(uid: int) -> tuple[dict, dict]:
    p = get_profile(uid)
    if not p["onboarded"]:
        raise HTTPException(409, "Finish the onboarding questions first.")
    return p["answers"], p["targets"]


def profile_text(uid: int) -> str:
    p = get_profile(uid)
    a, t = p["answers"], p["targets"]
    if not p["onboarded"]:
        return "The user hasn't finished onboarding yet, so there are no personal targets."
    cond = ", ".join(c.replace("_", " ") for c in a.get("conditions", [])) or "none"
    return (
        f"{a.get('name', 'User')}, {a['age']:g} y/o {a.get('gender')}, {a['weight_kg']:g} kg, {a['height_cm']:g} cm "
        f"(BMI {t['bmi']}, {t['bmi_category']}), target weight {a.get('target_weight_kg', '?')} kg, activity "
        f"{a.get('activity')}, goal {a.get('goal', '').replace('_', ' ')} at a {a.get('pace', 'normal')} pace. "
        f"Diet: {a.get('diet', 'vegetarian').replace('_', ' ')}. Cuisine: {', '.join(a.get('cuisine', [])) or 'any'}. "
        f"Health conditions: {cond}. Allergies/avoid: {a.get('allergies') or 'none'}; dislikes: "
        f"{a.get('dislikes') or 'none'}; likes: {a.get('likes') or 'not given'}. Meals per day: "
        f"{a.get('meals_per_day', 4)}. Daily targets: {t['calories']} kcal, protein {t['protein']} g, carbs "
        f"{t['carbs']} g, fat {t['fat']} g, fibre {t['fiber']} g, sugar under {t['sugar']} g, sodium under "
        f"{t['sodium']} mg, calcium {t['calcium']} mg, iron {t['iron']} mg, water {t['water_ml']} ml."
    )


def _text(value) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value if v)
    return str(value or "")


def plan_prefs(answers: dict) -> dict:
    cuisine = answers.get("cuisine") or answers.get("cuisines") or []
    return {"diet": answers.get("diet", "vegetarian"), "conditions": answers.get("conditions", []),
            "goal": answers.get("goal", "maintain"), "cuisine": cuisine if isinstance(cuisine, list) else [cuisine],
            "likes": _text(answers.get("likes")),
            "avoid": ", ".join(filter(None, [_text(answers.get("dislikes")), _text(answers.get("avoid")),
                                             _text(answers.get("allergies"))]))}


# --- Food log ------------------------------------------------------------------------------------


def add_log(uid: int, food_id: int, grams: float, meal: str, day: str | None = None) -> dict:
    food = FOODS_BY_ID.get(int(food_id))
    if not food:
        raise HTTPException(404, "Food not found")
    grams = max(1.0, min(float(grams), 3000))
    meal = meal if meal in MEALS else "snack"
    n = nutrients_for(food, grams)
    with engine.begin() as con:
        res = con.execute(insert(food_logs).values(user_id=uid, day=valid_day(day), meal=meal,
                                                   food_id=food["id"], food_name=food["name"], grams=grams, **n))
    return {"id": res.inserted_primary_key[0], "food_name": food["name"], "grams": grams, "meal": meal, **n}


def delete_log(uid: int, log_id: int) -> bool:
    with engine.begin() as con:
        return con.execute(delete(food_logs).where(food_logs.c.id == log_id, food_logs.c.user_id == uid)).rowcount > 0


def logs_between(uid: int, start: str, end: str) -> list[dict]:
    with engine.connect() as con:
        rows = con.execute(select(food_logs).where(food_logs.c.user_id == uid, food_logs.c.day >= start,
                                                   food_logs.c.day <= end).order_by(food_logs.c.id)).mappings().all()
    return [dict(r) for r in rows]


def day_summary(uid: int, day: str | None = None) -> dict:
    day = valid_day(day)
    _, targets = require_targets(uid)
    entries = logs_between(uid, day, day)
    totals = {k: round(sum(e[k] or 0 for e in entries), 1) for k in NUTRIENTS}
    burned = sum(w["calories"] for w in workouts_between(uid, day, day))
    tips = []
    if totals["protein"] < targets["protein"] * 0.6:
        tips.append("Protein is behind: add dal, paneer, curd, sprouts or eggs.")
    if totals["fiber"] < targets["fiber"] * 0.5:
        tips.append("Fibre is low: add a sabzi, salad, fruit or a millet roti.")
    if totals["sodium"] > targets["sodium"]:
        tips.append("Sodium is over your limit: skip pickles, papad and packaged snacks today.")
    if totals["sugar"] > targets["sugar"]:
        tips.append("Sugar is over your limit: swap sweets and sweetened chai for fruit or buttermilk.")
    by_meal = {m: [dict(e, created_at=str(e["created_at"])) for e in entries if e["meal"] == m] for m in MEALS}
    return {"day": day, "targets": targets, "totals": totals, "burned": round(burned),
            "remaining": round(targets["calories"] + burned - totals["calories"]),
            "meals": by_meal, "water_ml": get_water(uid, day), "tips": tips}


def history(uid: int, days: int = 14) -> list[dict]:
    end = today()
    start = end - timedelta(days=days - 1)
    logs = logs_between(uid, start.isoformat(), end.isoformat())
    out = []
    for i in range(days):
        d = (start + timedelta(days=i)).isoformat()
        rows = [log for log in logs if log["day"] == d]
        out.append({"day": d, "entries": len(rows), **{k: round(sum(r[k] or 0 for r in rows), 1) for k in NUTRIENTS}})
    return out


def frequent_foods(uid: int, limit: int = 12) -> list[dict]:
    start = (today() - timedelta(days=60)).isoformat()
    from collections import Counter

    logs = logs_between(uid, start, today().isoformat())
    counts = Counter(log["food_id"] for log in logs)
    last_grams = {log["food_id"]: log["grams"] for log in logs}
    return [{"food_id": fid, "name": FOODS_BY_ID[fid]["name"], "times": n, "grams": last_grams[fid],
             "serving_g": FOODS_BY_ID[fid]["serving_g"], "serving_label": FOODS_BY_ID[fid]["serving_label"]}
            for fid, n in counts.most_common(limit) if fid in FOODS_BY_ID]


# --- Water, weight, workouts ---------------------------------------------------------------------


def get_water(uid: int, day: str) -> float:
    with engine.connect() as con:
        row = con.execute(select(water.c.ml).where(water.c.user_id == uid, water.c.day == day)).first()
    return row[0] if row else 0


def add_water(uid: int, ml: float, day: str | None = None) -> float:
    day = valid_day(day)
    total = max(0.0, get_water(uid, day) + float(ml))
    with engine.begin() as con:
        if con.execute(update(water).where(water.c.user_id == uid, water.c.day == day).values(ml=total)).rowcount == 0:
            con.execute(insert(water).values(user_id=uid, day=day, ml=total))
    return total


def add_weight(uid: int, kg: float, day: str | None = None, waist_cm: float | None = None, note: str = "") -> dict:
    day = valid_day(day)
    kg = float(kg)
    if not 20 <= kg <= 350:
        raise HTTPException(422, "Weight must be between 20 and 350 kg.")
    with engine.begin() as con:
        values = {"weight_kg": kg, "waist_cm": waist_cm, "note": note or None}
        if con.execute(update(weights).where(weights.c.user_id == uid, weights.c.day == day).values(**values)).rowcount == 0:
            con.execute(insert(weights).values(user_id=uid, day=day, **values))
    return {"day": day, "weight_kg": kg}


def delete_weight(uid: int, weight_id: int) -> bool:
    with engine.begin() as con:
        return con.execute(delete(weights).where(weights.c.id == weight_id, weights.c.user_id == uid)).rowcount > 0


def weight_series(uid: int) -> list[dict]:
    with engine.connect() as con:
        rows = con.execute(select(weights).where(weights.c.user_id == uid).order_by(weights.c.day)).mappings().all()
    return [dict(r) for r in rows]


def latest_weight(uid: int) -> float:
    series = weight_series(uid)
    if series:
        return series[-1]["weight_kg"]
    return float(get_profile(uid)["answers"].get("weight_kg") or 65)


def add_workout(uid: int, activity: str, minutes: float, day: str | None = None, note: str = "") -> dict:
    activity = activity.lower().strip().replace(" ", "_")
    met = ACTIVITIES.get(activity, ACTIVITIES["sports_other"])
    minutes = max(1.0, min(float(minutes), 600))
    kcal = round(met * 3.5 * latest_weight(uid) / 200 * minutes)
    with engine.begin() as con:
        res = con.execute(insert(workouts).values(user_id=uid, day=valid_day(day), activity=activity,
                                                  minutes=minutes, calories=kcal, note=note or None))
    return {"id": res.inserted_primary_key[0], "activity": activity, "minutes": minutes, "calories": kcal, "met": met}


def delete_workout(uid: int, workout_id: int) -> bool:
    with engine.begin() as con:
        return con.execute(delete(workouts).where(workouts.c.id == workout_id, workouts.c.user_id == uid)).rowcount > 0


def workouts_between(uid: int, start: str, end: str) -> list[dict]:
    with engine.connect() as con:
        rows = con.execute(select(workouts).where(workouts.c.user_id == uid, workouts.c.day >= start,
                                                  workouts.c.day <= end).order_by(workouts.c.day, workouts.c.id)).mappings().all()
    return [dict(r) for r in rows]


def progress(uid: int) -> dict:
    """Weight trend with markers (start, goal, milestones reached), activity summary, streaks, badges."""
    answers, targets = require_targets(uid)
    series = weight_series(uid)
    start_w = float(answers.get("start_weight_kg") or (series[0]["weight_kg"] if series else answers["weight_kg"]))
    current = series[-1]["weight_kg"] if series else answers["weight_kg"]
    goal_w = float(answers.get("target_weight_kg") or start_w)
    total = goal_w - start_w
    done = current - start_w
    pct = round(max(0.0, min(1.0, done / total)) * 100) if total else 100
    markers = [{"label": "Start", "weight_kg": start_w, "day": series[0]["day"] if series else today().isoformat(),
                "reached": True}]
    for frac in (0.25, 0.5, 0.75):
        w = round(start_w + total * frac, 1)
        hit = next((s for s in series if (s["weight_kg"] <= w if total < 0 else s["weight_kg"] >= w)), None) if total else None
        markers.append({"label": f"{int(frac * 100)}% of goal", "weight_kg": w, "reached": bool(hit),
                        "day": hit["day"] if hit else None})
    goal_hit = next((s for s in series if (s["weight_kg"] <= goal_w if total < 0 else s["weight_kg"] >= goal_w)), None)
    markers.append({"label": "Goal", "weight_kg": goal_w, "reached": bool(goal_hit) and bool(total),
                    "day": goal_hit["day"] if goal_hit else None})

    end = today()
    week_start = (end - timedelta(days=6)).isoformat()
    week = workouts_between(uid, week_start, end.isoformat())
    month = workouts_between(uid, (end - timedelta(days=29)).isoformat(), end.isoformat())
    hist = history(uid, 30)
    logged_days = {h["day"] for h in hist if h["entries"]}
    streak, d = 0, end
    while d.isoformat() in logged_days:
        streak += 1
        d -= timedelta(days=1)
    in_range = [h for h in hist if h["entries"] and abs(h["calories"] - targets["calories"]) <= targets["calories"] * 0.1]
    active_minutes = sum(w["minutes"] for w in week)
    badges = []
    if streak >= 3:
        badges.append(f"🔥 {streak}-day logging streak")
    if active_minutes >= 150:
        badges.append("🏃 150+ active minutes this week (WHO goal)")
    if len(in_range) >= 5:
        badges.append(f"🎯 {len(in_range)} days on calorie target this month")
    for m in markers[1:]:
        if m["reached"]:
            badges.append(f"🏅 Reached {m['label'].lower()} ({m['weight_kg']} kg)")
    bmi_now = round(current / (answers["height_cm"] / 100) ** 2, 1)
    return {
        "weights": [{"id": s["id"], "day": s["day"], "weight_kg": s["weight_kg"], "waist_cm": s["waist_cm"]} for s in series],
        "start_kg": start_w, "current_kg": current, "goal_kg": goal_w, "progress_pct": pct, "markers": markers,
        "bmi": bmi_now, "weeks_to_goal": weeks_to_goal({**answers, "weight_kg": current}, targets),
        "workouts_week": [dict(w) for w in week], "active_minutes_week": active_minutes,
        "burned_week": round(sum(w["calories"] for w in week)),
        "workout_days_month": len({w["day"] for w in month}),
        "calorie_history": [{"day": h["day"], "calories": h["calories"], "protein": h["protein"]} for h in hist],
        "streak": streak, "days_on_target": len(in_range), "badges": badges,
        "activities": sorted(ACTIVITIES),
    }


# --- Plans ---------------------------------------------------------------------------------------


def save_plan(uid: int, title: str, kind: str, plan: dict, notes: str = "", request: str = "") -> int:
    with engine.begin() as con:
        res = con.execute(insert(plans).values(user_id=uid, title=title[:160], kind=kind, plan=dumps(plan),
                                               notes=notes, request=request or None))
    return res.inserted_primary_key[0]


def list_plans(uid: int) -> list[dict]:
    with engine.connect() as con:
        rows = con.execute(select(plans.c.id, plans.c.title, plans.c.kind, plans.c.request, plans.c.created_at)
                           .where(plans.c.user_id == uid).order_by(desc(plans.c.id)).limit(30)).mappings().all()
    return [dict(r, created_at=str(r["created_at"])) for r in rows]


def get_plan(uid: int, plan_id: int) -> dict:
    with engine.connect() as con:
        row = con.execute(select(plans).where(plans.c.id == plan_id, plans.c.user_id == uid)).mappings().first()
    if not row:
        raise HTTPException(404, "Plan not found")
    return {"id": row["id"], "title": row["title"], "kind": row["kind"], "request": row["request"],
            "notes": row["notes"], "created_at": str(row["created_at"]), **loads(row["plan"], {})}


def delete_plan(uid: int, plan_id: int) -> bool:
    with engine.begin() as con:
        return con.execute(delete(plans).where(plans.c.id == plan_id, plans.c.user_id == uid)).rowcount > 0


# --- Chat ----------------------------------------------------------------------------------------


def add_chat(uid: int, role: str, content: str, meta: dict | None = None):
    with engine.begin() as con:
        con.execute(insert(chat_messages).values(user_id=uid, role=role, content=content,
                                                 meta=dumps(meta) if meta else None))


def chat_history(uid: int, limit: int = 30) -> list[dict]:
    with engine.connect() as con:
        rows = con.execute(select(chat_messages).where(chat_messages.c.user_id == uid)
                           .order_by(desc(chat_messages.c.id)).limit(limit)).mappings().all()
    return [{"role": r["role"], "content": r["content"], "meta": loads(r["meta"]), "created_at": str(r["created_at"])}
            for r in reversed(rows)]


def clear_chat(uid: int):
    with engine.begin() as con:
        con.execute(delete(chat_messages).where(chat_messages.c.user_id == uid))


def export_all(uid: int) -> dict:
    start, end = "0000-01-01", "9999-12-31"
    return {"exported_at": now().isoformat(), "profile": get_profile(uid), "food_logs": [
        dict(r, created_at=str(r["created_at"])) for r in logs_between(uid, start, end)],
        "weights": weight_series(uid), "workouts": workouts_between(uid, start, end),
        "plans": list_plans(uid), "chat": chat_history(uid, 500)}

