"""Indian food dataset pipeline: raw CSVs -> one clean, enriched table the app and the RAG index use.

    python pipeline/build_dataset.py            # writes data/processed/indian_foods.csv + pipeline_report.json

Stages (cleaning rules follow notebooks/Indian_Foods_Combined_Analysis.ipynb):

1. Ingest      data/raw/Indian_Food_Nutrition_Processed.csv (1,014 home-cooked dishes, per 100 g)
               data/raw/packaged_foods_india.csv            (852 branded products, per label serving)
2. Clean       parse messy label numbers ('7,65', '<1', typos), fix energy reported in kJ (Atwater check),
               normalise packaged values to per 100 g, drop physically implausible rows, blank implausible
               sodium in soups/pulaos (>3,000 mg/100 g), de-duplicate names.
3. Enrich      food group (notebook rules), meal slots (breakfast / main / side / snack / drink / dessert),
               diet type (vegan / vegetarian / eggetarian / non-vegetarian), Jain-friendliness, gluten,
               regional cuisine, typical household portion in grams (ICMR-NIN style household measures),
               UK FSA traffic-light flags (high fat / sugar / salt), protein density, an approximate
               glycaemic band, and search tags.
4. Export      data/processed/indian_foods.csv and a JSON report of every fix applied.

Standard library only, so it also runs inside the Docker build.
"""
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "processed"

NUTRIENTS = ["calories", "protein", "carbs", "fat", "fiber", "sugar", "sodium", "calcium", "iron"]


# --- 1-2. Ingest and clean -----------------------------------------------------------------------


def to_number(val):
    """'7,65' -> 7.65 ; '<1' -> 1.0 (upper bound) ; '5.928.8' / '4L8' / '' -> None"""
    if val is None:
        return None
    s = str(val).strip().replace(",", ".").lstrip("<").strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def clean_name(name: str) -> str:
    name = re.sub(r"[®™]", "", name or "")
    name = " ".join(name.split()).strip(" -")
    if name.isupper() and len(name) > 3:
        name = name.title()
    return name


def load_traditional(report: dict) -> list[dict]:
    rows = []
    with open(RAW / "Indian_Food_Nutrition_Processed.csv", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            food = {
                "name": clean_name(r["Dish Name"]), "source": "Home-cooked", "brand": "", "category": "",
                "calories": to_number(r["Calories (kcal)"]), "carbs": to_number(r["Carbohydrates (g)"]),
                "protein": to_number(r["Protein (g)"]), "fat": to_number(r["Fats (g)"]),
                "sugar": to_number(r["Free Sugar (g)"]), "fiber": to_number(r["Fibre (g)"]),
                "sodium": to_number(r["Sodium (mg)"]), "calcium": to_number(r["Calcium (mg)"]),
                "iron": to_number(r["Iron (mg)"]), "vitamin_c": to_number(r["Vitamin C (mg)"]),
                "folate": to_number(r["Folate (µg)"]), "sat_fat": None, "ingredients": "",
            }
            salty_ok = re.search(r"pickle|achaar|achar|masala|powder", food["name"], re.I)
            if food["sodium"] and food["sodium"] > 3000 and not salty_ok:
                report["sodium_blanked"].append(food["name"])
                food["sodium"] = None
            # Deep-fried recipes count all the oil in the kadhai, not the oil the food absorbs (poori at
            # 740 kcal/100 g, boondi raita at 690). IFCT 2017 puts fried Indian snacks and breads at about
            # 15-25 g fat/100 g, so fat above 40 g in a cooked dish is capped at 22 g and energy recomputed.
            fat_ok = re.search(r"ghee|butter|oil|nut|almond|cashew|peanut|seed|coconut|chocolate|chikki|"
                               r"ladoo|laddu|halwa|barfi|burfi|mayonnaise|dressing", food["name"], re.I)
            if (food["fat"] or 0) > 40 and not fat_ok:
                excess = food["fat"] - 22
                food["fat"] = 22.0
                food["calories"] = max(0.0, food["calories"] - excess * 9)
                report["frying_oil_capped"].append(food["name"])
            rows.append(food)
    return rows


def load_packaged(report: dict) -> list[dict]:
    rows = []
    with open(RAW / "packaged_foods_india.csv", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            n = {k: to_number(r[c]) for k, c in [
                ("calories", "Calories_kcal"), ("carbs", "Carbohydrates_g"), ("protein", "Proteins_g"),
                ("fat", "Total_Fat_g"), ("sat_fat", "Saturated_Fat_g"), ("sugar", "Sugar_g"),
                ("sodium", "Sodium_mg"), ("fiber", "Dietary_Fiber_g"), ("calcium", "Calcium_mg"),
                ("iron", "Iron_mg")]}
            name = clean_name(r["Item name"])
            serving = to_number(r["Serving_Size_g"]) or 100.0
            # Energy in kJ instead of kcal? reported / Atwater-estimate close to 4.184
            atwater = 4 * (n["carbs"] or 0) + 4 * (n["protein"] or 0) + 9 * (n["fat"] or 0)
            if n["calories"] and atwater and 3.6 <= n["calories"] / atwater <= 4.8:
                n["calories"] /= 4.184
                report["kj_fixed"].append(name)
            if serving != 100:
                factor = 100 / serving
                n = {k: (v * factor if v is not None else None) for k, v in n.items()}
                report["rescaled_to_100g"] += 1
            macro_sum = sum(n[k] or 0 for k in ("carbs", "protein", "fat"))
            implausible = ((n["calories"] or 0) > 900 or macro_sum > 105
                           or any((n[k] or 0) > 100 for k in ("carbs", "protein", "fat", "sugar", "fiber"))
                           or (n["sugar"] or 0) > (n["carbs"] or 0) + 1)
            if implausible:
                report["implausible_dropped"].append(name)
                continue
            category = (r["Category"] or "").strip().upper().replace("ICEREAMES", "ICE CREAM")
            rows.append({
                "name": name, "source": "Packaged", "brand": (r["Brand_Name"] or "").strip().title(),
                "category": category.title(), "sub_category": (r["Sub_Category"] or "").strip().title(),
                **n, "vitamin_c": None, "folate": None,
                "ingredients": " ".join((r["Ingredients"] or "").split())[:400],
                "label_serving_g": serving,
            })
    return rows


# --- 3. Enrich -----------------------------------------------------------------------------------

PKG_GROUP = {"JUICE": "Beverages", "CHOCOLATE": "Sweets & Desserts", "SWEETS": "Sweets & Desserts",
             "ICE CREAM": "Sweets & Desserts", "BISCUIT": "Biscuits & Bakery", "CAKE": "Biscuits & Bakery",
             "WAFER": "Biscuits & Bakery", "WAFFLE": "Biscuits & Bakery", "SUNFEAST": "Biscuits & Bakery",
             "SNACKS": "Snacks", "SAUCE": "Sauces & Condiments", "SPREAD": "Sauces & Condiments",
             "INSTANT FOOD": "Meals", "DAIRY": "Dairy"}

TRAD_RULES = [  # ordered; first match wins (from the analysis notebook)
    ("Sauces & Condiments", r"chutney|pickle|achaar|achar|sauce|jam\b|marmalade|murabba|preserve|dressing|"
                            r"mayonnaise|\bdip\b|jelly|icing|frosting|masala$|masala\)|powder|panch phoran|spice|filling|"
                            r"baghar|tadka|stock\b"),
    ("Meals", r"soup|consomme|sandwich|curry|pulao|biryani|biriyani|khichdi|khichri|\bdal\b|rasam|sambar"),
    ("Beverages", r"\btea\b|coffee|milkshake|shake|sharbat|squash|punch|lassi|drink|juice|\bpani\b|"
                  r"(?<!cress )water|cocoa|nog|mintade|lemonade|thandai|kanji|smoothie|hot chocolate|kehwa|"
                  r"jal jeera|cooler|panna"),
    ("Biscuits & Bakery", r"biscuit|cookie|(?<!pan)cake|pastry|pastries|muffin|tart|\bpie\b|puff|choux|brownie|"
                          r"flan|cream horn|eclair"),
    ("Sweets & Desserts", r"kheer|halwa|burfi|barfi|ladoo|laddoo|ice cream|pudding|custard|mousse|\bfool\b|"
                          r"sundae|alaska|bavarian|gunjia|ghujia|jamun|rasgulla|chum chum|mal pua|payasam|"
                          r"shrikhand|chikki|brittle|candy|sweet(?! corn| potato| and sour|.*salty)|meetha|"
                          r"jalebi|sandesh|trifle|souffle|meringue|pavlova|whip|delight|fudge|toffee|shahi tukre"),
    ("Snacks", r"pakora|pakoda|samosa|chips|\bsev\b|mathri|cutlet|dhokla|khaman|khakhra|chaat|chat\b|vada|"
               r"kachori|namkeen|bhujia|chivda|chiwda|murmur|muthia|tikka|shaslik|patties|burger|nuggets|popcorn|"
               r"roasted channa|fritter|namak paras|tikki|kebab|makhana"),
    ("Dairy", r"raita|yogurt|curd|dahi|paneer(?!.*(pulao|kheer|tikka|cutlet|curry|sandwich|paratha|parantha))|"
              r"cheese(?!.*(pancake|pie|omel|souffle|sandwich|pizza))|milk\b"),
]

MEAT = r"chicken|mutton|lamb|meat|keema|kheema|fish|prawns?|shrimps?|crab|liver|pork|bacon|ham\b|beef|tuna|" \
       r"salmon|sardines?|mackerel|murgh|gosht|machli|jhinga|boti|kebab|chops|meatballs?|nargisi(?!.*veg)"
EGG = r"\begg|omelette|omlet|anda\b|ande\b|meringue|souffle|mayonnaise|custard"
DAIRY = r"milk|curd|dahi|paneer|cheese|ghee|butter|cream|khoa|khoya|lassi|raita|yogurt|kheer|malai|rabri|" \
        r"shrikhand|kulfi|ice cream|chaas|buttermilk|paneer|rasgulla|sandesh|burfi|peda|chocolate"
ONION_GARLIC_ROOTS = r"onion|pyaz|pyaaz|garlic|lahsun|lasun|potato|aloo|carrot|gajar|beetroot|chukandar|radish|" \
                     r"mooli|ginger|adrak|sweet potato|shakarkandi|arbi|yam|kand|turnip|shalgam|mushroom|brinjal|baingan"
WHEAT = r"roti|chapati|phulka|paratha|parantha|poori|puri\b|naan|kulcha|bread|sandwich|toast|upma|suji|sooji|rava|" \
        r"semolina|daliya|dalia|porridge|vermicelli|semiya|seviyan|pasta|spaghetti|macaroni|noodle|chowmein|" \
        r"pizza|biscuit|cake|samosa|kachori|wheat|maida|atta|burger|bhatura|\bpie\b|patties|pancake|dhokli|puff|" \
        r"cookie|rusk|muesli|cornflakes|khakhra|mathri|namak paras|wafer"

REGIONS = {
    "South Indian": r"dosa|idli|sambar|rasam|uttapam|appam|avial|thoran|poriyal|pongal|kootu|bisi bele|curd rice|"
                    r"payasam|vada|upma|puttu|aval|perugu|daddojanam|thayir|kozhukattai|pesarattu|ragi|coconut|"
                    r"chettinad|malabar|nimmakaya|elumichai|puli|chintapandu|charu|saaru|foogath|kanji",
    "North Indian": r"paratha|parantha|rajma|rajmah|chole|chhole|paneer|naan|kulcha|saag|makki|kadhi|dal makhani|"
                    r"korma|butter chicken|tandoori|kofta|dum aloo|bhatura|aloo|matar|jeera|lassi|pulao|biryani|"
                    r"kheer|halwa|amritsari|punjabi|kashmiri|yakhni|rogan",
    "West Indian": r"dhokla|thepla|khakhra|pav bhaji|poha|misal|vada pav|puran|shrikhand|dhansak|undhiyu|khaman|"
                   r"handvo|sabudana|kokum|sol kadhi|bhakri|goan|vindaloo|xacuti|dabeli|muthia",
    "East Indian": r"bengal|bengali|machli|luchi|sandesh|rasgulla|momo|dalma|litti|ghugni|pitha|shorshe|chingri|"
                   r"posto|thukpa|chum chum|mishti|aloo posto|panch phoran",
}

SLOTS = {
    "breakfast": r"poha|aval|chiwda|upma|idli|dosa|uttapam|cheela|chilla|daliya|dalia|porridge|oats|omelette|"
                 r"omlet|poached egg|boiled egg|scrambled|egg sandwich|paratha|parantha|dhokla|besan|sandwich|"
                 r"pongal|thepla|appam|puttu|muesli|cornflakes|pancake|toast|vermicelli upma|sabudana khichdi|"
                 r"pesarattu|handvo|smoothie|banana",
    "staple": r"chapati|roti\b|phulka|parantha|paratha|pulao|jeera rice|zeera|rice\b|khichdi|khichri|"
              r"makki|bajra|jowar|ragi|paushtik|missi|curd rice|lemon rice|millet|quinoa|naan|kulcha|bhakri|"
              r"dosa|appam",
    "main": r"\bdal\b|dal |\bdhal|sambar|rasam|kadhi|rajma|rajmah|chole|channa|chana|chaane|chane|lobia|masoor|"
            r"moong|urad|arhar|toor|paneer|tofu|soya|nutrinugget|chicken|fish|machli|prawn|jhinga|egg curry|anda|"
            r"mutton|keema|kebab|tikka|dhansak|korma|curry|stew",
    "side": r"sabzi|subzi|aloo|matar|palak|saag|bhindi|okra|gobhi|cauliflower|cabbage|pattagobhi|baingan|brinjal|"
            r"bhartha|lauki|ghiya|tori|karela|capsicum|shimla|foogath|thoran|poriyal|jalfrezi|mixed vegetable|"
            r"mushroom|methi|tinda|kaddu|pumpkin|arbi|kathal|carrot|gajar|beetroot|avial|baked vegetables|"
            r"raita|salad|kachumber|curd\b|dahi\b",
    "snack": r"sprout|chaat|chat\b|dhokla|makhana|roasted|fruit salad|soup|idli|corn|bhel|murmure|puffed|khakhra|"
             r"yogurt|fruit|nuts|chikki|sandwich|cutlet|tikki",
    "drink": r"\btea\b|chai|coffee|milk\b|buttermilk|chaas|chhaach|lassi|kehwa|jal jeera|nimbu|lemonade|smoothie|"
             r"juice|shake|sharbat|panna|thandai|kanji|cooler|coconut water",
}


def first_match(name: str, rules) -> str:
    for label, pat in rules:
        if re.search(pat, name, re.I):
            return label
    return ""


def diet_type(food: dict) -> str:
    text = f"{food['name']} {food.get('ingredients', '')}"
    if re.search(MEAT, food["name"], re.I) or re.search(r"\b(chicken|mutton|fish|gelatin)\b", food.get("ingredients", ""), re.I):
        return "non_vegetarian"
    if re.search(EGG, food["name"], re.I) or re.search(r"\begg", food.get("ingredients", ""), re.I):
        return "eggetarian"
    if re.search(DAIRY, text, re.I) or food.get("food_group") == "Dairy":
        return "vegetarian"
    return "vegan"


SERVING_RULES = [  # (regex, grams, household measure); first match wins (whole-word prefix match)
    (r"curd rice|lemon rice|tamarind rice|jeera rice|zeera rice", 150, "1 plate"),
    (r"phulka|chapati|roti\b|bhakri", 40, "1 roti"),
    (r"paratha|parantha|thepla", 80, "1 paratha"),
    (r"poori|puri\b|luchi", 25, "1 poori"),
    (r"naan|kulcha|bhatura", 90, "1 piece"),
    (r"uttapam", 120, "1 uttapam"),
    (r"dosa|pesarattu|appam", 100, "1 dosa"),
    (r"idli", 40, "1 idli"),
    (r"cheela|chilla|pancake", 80, "1 chilla"),
    (r"samosa|kachori", 60, "1 piece"),
    (r"vada|cutlet|tikki|kebab|patties", 50, "1 piece"),
    (r"pakora|pakoda|fritter", 50, "4-5 pieces"),
    (r"dhokla|khaman|muthia|handvo", 75, "3 pieces"),
    (r"sandwich|burger", 120, "1 sandwich"),
    (r"omelette|omlet", 60, "1 egg omelette"),
    (r"poached egg|boiled egg", 50, "1 egg"),
    (r"burfi|barfi|ladoo|laddoo|peda|chikki|brittle|gujia|ghujia|jalebi|sandesh|rasgulla|jamun|chum chum", 30, "1 piece"),
    (r"ice cream|kulfi", 75, "1 scoop"),
    (r"chutney|pickle|achaar|achar|sauce|dressing|dip\b|jam\b|mayonnaise|powder|masala\)|masala$", 15, "1 tbsp"),
    (r"\btea\b|chai|coffee|kehwa", 150, "1 cup"),
    (r"soup|consomme|shorba|rasam", 200, "1 bowl"),
    (r"lassi|buttermilk|chaas|milk\b|shake|smoothie|juice|sharbat|panna|lemonade|jal jeera|thandai|cooler|drink|"
     r"kanji|squash|punch", 200, "1 glass"),
    (r"raita|curd|dahi|yogurt", 100, "1 small bowl"),
    (r"salad|kachumber", 100, "1 bowl"),
    (r"rice|pulao|biryani|biriyani|khichdi|khichri|pongal|bisi bele", 150, "1 plate"),
    (r"soup|consomme|shorba", 200, "1 bowl"),
    (r"poha|upma|daliya|dalia|porridge|oats|sabudana|vermicelli|semiya|seviyan|sprouts upma", 150, "1 plate"),
    (r"kheer|halwa|payasam|pudding|custard|mousse|shrikhand|souffle|trifle", 100, "1 bowl"),
    (r"cake|pastry|pie\b|tart|muffin|brownie", 60, "1 slice"),
    (r"biscuit|cookie", 25, "2-3 biscuits"),
    (r"\bdal\b|dal |dhal|sambar|kadhi|curry|sabzi|subzi|bhartha|korma|stew|rajma|rajmah|chole|channa|chana|"
     r"lobia|masoor|moong|urad|arhar|paneer|aloo|matar|palak|saag|kofta|keema|chicken|mutton|fish|prawn", 150,
     "1 katori"),
]
PKG_SERVING = {"Biscuit": (25, "2-3 biscuits"), "Chocolate": (25, "1 small bar"), "Snacks": (30, "1 small pack"),
               "Juice": (200, "1 glass"), "Ice Cream": (75, "1 scoop"), "Instant Food": (70, "1 pack"),
               "Sweets": (30, "1 piece"), "Cake": (40, "1 piece"), "Spread": (15, "1 tbsp"),
               "Sauce": (15, "1 tbsp"), "Dairy": (100, "1 cup"), "Waffle": (30, "1 piece")}


def serving(food: dict) -> tuple[float, str]:
    if food["source"] == "Packaged":
        label = food.get("label_serving_g")
        if label and label != 100 and 5 <= label <= 400:
            return label, "1 serving (label)"
        return PKG_SERVING.get(food["category"], (50, "1 serving"))
    for pat, grams, measure in SERVING_RULES:
        if re.search(rf"\b(?:{pat})", food["name"], re.I):
            return grams, measure
    return 100, "1 serving"


def gi_band(food: dict) -> str:
    """Rough glycaemic band from composition and known low-GI ingredients (not a measured GI)."""
    name, carbs = food["name"], food["carbs"] or 0
    if carbs < 10:
        return "low"
    fibre_ratio = (food["fiber"] or 0) / max(carbs, 1)
    if re.search(r"dal|rajma|chana|channa|moong|sprout|lobia|masoor|urad|soya|ragi|jowar|bajra|oats|barley|"
                 r"quinoa|millet|methi|curd|dahi|raita|paneer", name, re.I) or fibre_ratio > 0.15:
        return "low"
    if (food["sugar"] or 0) > 15 or re.search(r"white bread|maida|cornflakes|puffed|murmure|instant|jalebi|"
                                               r"glucose|potato chips|plain rice|boiled rice", name, re.I):
        return "high"
    return "medium"


def tags(food: dict) -> list[str]:
    cal = max(food["calories"] or 1, 1)
    t = []
    if (food["protein"] or 0) * 4 / cal >= 0.2:
        t.append("high protein")
    if (food["fiber"] or 0) >= 5:
        t.append("high fibre")
    if (food["iron"] or 0) >= 3:
        t.append("iron rich")
    if (food["calcium"] or 0) >= 150:
        t.append("calcium rich")
    if cal <= 100:
        t.append("low calorie")
    if food["high_salt"]:
        t.append("high salt")
    if food["high_sugar"]:
        t.append("high sugar")
    if food["high_fat"]:
        t.append("high fat")
    if food["gi_band"] == "low" and not food["high_sugar"]:
        t.append("diabetes friendly")
    if food["sodium"] is not None and food["sodium"] <= 120:
        t.append("low sodium")
    return t


def enrich(food: dict) -> dict:
    name = food["name"]
    if food["source"] == "Packaged":
        food["food_group"] = PKG_GROUP.get(food["category"].upper(), "Snacks")
    else:
        food["food_group"] = first_match(name, TRAD_RULES) or "Meals"
    food["diet"] = diet_type(food)
    food["jain_friendly"] = food["diet"] in ("vegan", "vegetarian") and not re.search(
        ONION_GARLIC_ROOTS, f"{name} {food.get('ingredients', '')}", re.I)
    food["contains_gluten"] = bool(re.search(WHEAT, f"{name} {food.get('ingredients', '')}", re.I))
    food["region"] = first_match(name, REGIONS.items()) or ("Packaged" if food["source"] == "Packaged" else "Pan-Indian")
    slots = [s for s, pat in SLOTS.items() if re.search(rf"\b(?:{pat})", name, re.I)]
    if re.search(r"\b(soup|consomme|shorba)\b", name, re.I):
        slots = ["snack"]
    if food["food_group"] in ("Sweets & Desserts", "Biscuits & Bakery"):
        slots = ["dessert"]
    elif food["food_group"] == "Sauces & Condiments":
        slots = ["condiment"]
    elif food["food_group"] == "Beverages":
        slots = ["drink"]
    elif not slots:
        slots = ["snack"] if food["food_group"] == "Snacks" else ["main"]
    food["meal_slots"] = slots
    food["serving_g"], food["serving_label"] = serving(food)
    food["high_fat"] = (food["fat"] or 0) > 17.5
    food["high_sugar"] = (food["sugar"] or 0) > 22.5
    food["high_salt"] = (food["sodium"] or 0) > 600
    food["protein_per_100kcal"] = round((food["protein"] or 0) / max(food["calories"] or 1, 1) * 100, 2)
    food["gi_band"] = gi_band(food)
    food["tags"] = tags(food)
    return food


# --- 4. Export -----------------------------------------------------------------------------------

COLUMNS = ["id", "name", "source", "brand", "category", "food_group", "region", "diet", "jain_friendly",
           "contains_gluten", "meal_slots", "serving_g", "serving_label", *NUTRIENTS, "sat_fat", "vitamin_c",
           "folate", "high_fat", "high_sugar", "high_salt", "protein_per_100kcal", "gi_band", "tags", "ingredients"]


def build() -> dict:
    report = {"sodium_blanked": [], "kj_fixed": [], "rescaled_to_100g": 0, "implausible_dropped": [],
              "duplicates_dropped": [], "zero_calorie_dropped": [], "macros_rescaled_to_energy": [],
              "frying_oil_capped": []}
    foods = load_traditional(report) + load_packaged(report)
    seen, out = set(), []
    for f in foods:
        if not f["calories"] or f["calories"] <= 0:
            report["zero_calorie_dropped"].append(f["name"])
            continue
        key = (f["name"].lower(), f["brand"].lower())
        if key in seen:
            report["duplicates_dropped"].append(f["name"])
            continue
        seen.add(key)
        # Energy must agree with Atwater factors (4/4/9). Where the macros are several times the stated
        # energy (mostly home-made soups whose macros were entered per serving), scale them to the energy.
        atwater = 4 * ((f["protein"] or 0) + (f["carbs"] or 0)) + 9 * (f["fat"] or 0)
        if atwater - f["calories"] > max(60, 0.35 * atwater):
            ratio = f["calories"] / atwater
            for k in ("protein", "carbs", "fat", "fiber", "sugar", "sat_fat"):
                if f.get(k) is not None:
                    f[k] *= ratio
            report["macros_rescaled_to_energy"].append(f["name"])
        for k in NUTRIENTS + ["sat_fat", "vitamin_c", "folate"]:
            if f.get(k) is not None:
                f[k] = round(f[k], 2)
        out.append(enrich(f))
    for i, f in enumerate(out, start=1):
        f["id"] = i

    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "indian_foods.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        for f in out:
            row = dict(f)
            row["meal_slots"] = "|".join(f["meal_slots"])
            row["tags"] = "|".join(f["tags"])
            w.writerow(row)

    summary = {
        "rows": len(out),
        "by_source": Counter(f["source"] for f in out),
        "by_food_group": Counter(f["food_group"] for f in out),
        "by_diet": Counter(f["diet"] for f in out),
        "by_region": Counter(f["region"] for f in out),
        "by_gi_band": Counter(f["gi_band"] for f in out),
        "high_flags": {k: sum(1 for f in out if f[k]) for k in ("high_fat", "high_sugar", "high_salt")},
        "fixes": {k: (len(v) if isinstance(v, list) else v) for k, v in report.items()},
        "examples": {k: v[:10] for k, v in report.items() if isinstance(v, list)},
    }
    (OUT / "pipeline_report.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


if __name__ == "__main__":
    s = build()
    print(json.dumps({k: s[k] for k in ("rows", "by_source", "by_diet", "by_region", "fixes")}, indent=1))
    sys.exit(0)
