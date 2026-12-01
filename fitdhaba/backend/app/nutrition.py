"""Daily targets from the onboarding answers.

Energy: Mifflin-St Jeor BMR x activity factor, adjusted for the goal and pace (7,700 kcal ~ 1 kg).
Protein: grams per kg body weight by goal (ICMR-NIN 2020 RDA 0.83 g/kg as the floor; higher for weight loss
and muscle gain, lower for kidney disease). Fat: 25-35% of energy. Carbs: the rest. Sodium, sugar, fibre,
calcium, iron and water follow ICMR-NIN / WHO guidance; conditions tighten them.
"""

ACTIVITY = {"sedentary": 1.2, "light": 1.375, "moderate": 1.55, "active": 1.725, "athlete": 1.9}
PACE_KG_PER_WEEK = {"slow": 0.25, "normal": 0.5, "fast": 0.75}
PROTEIN_G_PER_KG = {"weight_loss": 1.4, "muscle_gain": 1.8, "athletic_performance": 1.6, "maintain": 1.0,
                    "general_health": 1.0, "manage_condition": 1.0}
CONDITIONS = ["diabetes", "prediabetes", "pcos", "thyroid", "hypertension", "heart_disease", "kidney_disease",
              "celiac", "ibs", "anemia", "high_cholesterol", "fatty_liver", "pregnancy"]


def bmi(weight: float, height_cm: float) -> float:
    return round(weight / (height_cm / 100) ** 2, 1)


def bmi_category(value: float) -> str:
    # Asian-Indian cut-offs (WHO expert consultation 2004; used by ICMR): overweight from 23, obese from 25
    if value < 18.5:
        return "Underweight"
    if value < 23:
        return "Healthy"
    if value < 25:
        return "Overweight"
    return "Obese"


def compute_targets(a: dict) -> dict:
    age, weight, height = float(a["age"]), float(a["weight_kg"]), float(a["height_cm"])
    gender = a.get("gender", "female")
    goal = a.get("goal", "maintain")
    conditions = [c for c in a.get("conditions", []) if c in CONDITIONS]
    bmr = 10 * weight + 6.25 * height - 5 * age + (5 if gender == "male" else -161)
    tdee = bmr * ACTIVITY.get(a.get("activity", "light"), 1.375)
    pace = PACE_KG_PER_WEEK.get(a.get("pace", "normal"), 0.5)
    adjust = {"weight_loss": -pace * 1100, "muscle_gain": 300, "athletic_performance": 200}.get(goal, 0)
    if "pregnancy" in conditions:
        adjust = max(adjust, 350)
    floor = 1200 if gender == "female" else 1500
    calories = max(floor, round(tdee + adjust))

    protein_per_kg = PROTEIN_G_PER_KG.get(goal, 1.0)
    if "kidney_disease" in conditions:
        protein_per_kg = 0.7
    protein = round(min(protein_per_kg * weight, calories * 0.35 / 4))
    fat_share = 0.35 if {"diabetes", "prediabetes", "pcos"} & set(conditions) else 0.27
    if {"heart_disease", "high_cholesterol", "fatty_liver"} & set(conditions):
        fat_share = 0.25
    fat = round(calories * fat_share / 9)
    carbs = max(0, round((calories - protein * 4 - fat * 9) / 4))

    sodium = 2000  # WHO: < 2 g sodium (5 g salt) a day
    if {"hypertension", "heart_disease", "kidney_disease"} & set(conditions):
        sodium = 1500
    sugar = 25 if not {"diabetes", "prediabetes", "pcos", "fatty_liver"} & set(conditions) else 15
    iron = 29 if gender == "female" and age < 50 else (17 if gender == "male" else 21)  # ICMR-NIN 2020 RDA
    if "anemia" in conditions:
        iron += 5
    return {
        "bmr": round(bmr), "tdee": round(tdee), "calories": calories, "protein": protein, "carbs": carbs,
        "fat": fat, "fiber": 30 if calories >= 1800 else 25, "sugar": sugar, "sodium": sodium,
        "calcium": 1000 if age < 50 or gender == "male" else 1200, "iron": iron,
        "water_ml": round(weight * 35 / 250) * 250,
        "bmi": bmi(weight, height), "bmi_category": bmi_category(bmi(weight, height)),
        "weekly_change_kg": -pace if goal == "weight_loss" else (0.25 if goal == "muscle_gain" else 0),
    }


def weeks_to_goal(answers: dict, targets: dict) -> int | None:
    try:
        diff = float(answers["target_weight_kg"]) - float(answers["weight_kg"])
    except (KeyError, TypeError, ValueError):
        return None
    rate = targets.get("weekly_change_kg") or 0
    if not rate or diff == 0 or (diff > 0) != (rate > 0):
        return None
    return max(1, round(abs(diff / rate)))
