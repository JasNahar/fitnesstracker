# Indian Diet Fitness Tracker (FitDhaba) 🥗

FitDhaba is an Indian diet and fitness tracker with accounts, an onboarding questionnaire, meal plans built
from your history or from a custom request, a weight and workout tracker with milestone markers, and an
agentic AI coach (LangGraph + RAG over ChromaDB + Gemini).

**Live:** https://fitnesstracker-yziw.onrender.com

## What you can do

1. **Create an account or log in.** Accounts use email and password (scrypt hashes, signed tokens).
2. **Answer the onboarding questions**: age, sex, height, weight, goal, target weight and pace, activity,
   diet (vegetarian, eggetarian, non-vegetarian, vegan, Jain), cuisines, meals a day, health conditions,
   likes, dislikes and allergies. You get daily targets from Mifflin-St Jeor and ICMR-NIN 2020.
3. **Today**: a calorie ring, macro and limit bars, food search over 1,821 foods with household portions,
   "describe a meal" logging, water and tips.
4. **Meal plans**: *From my history* uses the foods you log most and fixes the gaps in your last 4 weeks.
   *Custom* takes any request ("3-day South Indian, high protein, no paneer"). Gemini reads it, the planner
   builds it, and the coach writes notes. Save plans and log any meal in one click.
5. **Tracker**: weight chart with goal line and 25/50/75% milestone markers, workouts with MET-based
   calories, WHO 150-minute bar, streaks, badges and a 4-week eating heatmap.
6. **AI coach**: chat that reads your data, searches foods, logs meals, weights and workouts, and builds
   plans, with every tool call and retrieved source shown.
7. **Account menu** (avatar, top right): profile and goals, settings (name, password, theme, export data,
   delete account) and sign out.

## Run the app

```bash
cd fitdhaba/backend
pip install -r requirements.txt
cp .env.example .env        # add GOOGLE_API_KEY from https://aistudio.google.com/apikey
uvicorn app.main:app --reload --port 8000
# open http://127.0.0.1:8000
```

Without a key the app still works: tracking, plans and a retrieval-only coach run in offline mode.
Without `DATABASE_URL` it stores data in SQLite; on Render it uses Postgres.
Run the tests with `pip install pytest httpx && pytest tests`.

## Indian food dataset pipeline

`python pipeline/build_dataset.py` turns the two raw CSVs in `data/raw/` into `data/processed/indian_foods.csv`
(all values per 100 g) and `pipeline_report.json`. It does the following:

* **Cleans**: kJ to kcal, packaged labels to per 100 g, implausible rows dropped, soup sodium and macros
  entered per serving fixed, and recipes that counted all the frying oil capped (IFCT 2017 ranges).
* **Enriches**: food group, region, diet type, Jain-friendly, gluten, meal slots, household serving
  (1 roti = 40 g, 1 katori = 150 g), FSA high fat/sugar/salt flags, GI band and tags.

The research behind it is in `docs/research.md`.

## Architecture

```text
Browser SPA (login · onboarding · Today · Meal plans · Tracker · AI coach · Settings)
   │  /api/*  (Bearer token)
FastAPI ── account / tracking / coach routers ── SQLAlchemy ── Postgres (Render) or SQLite
   │            users, profiles, food_logs, weights, workouts, water, plans, chat_messages
   ├─ planner.py: rule-based Indian meal planner (calorie fit, protein boosters, fat control,
   │              diet, condition, cuisine, likes and avoids, history favourites)
   └─ /api/coach/chat ─► LangGraph StateGraph
          START → retrieve ──► agent (Gemini + tools) ◄──► tools ──► END
          ChromaDB "knowledge" (ICMR, WHO, conditions, fitness; Gemini embeddings)
          ChromaDB "foods" (1,821 foods)
          tools: get_my_profile, get_today_summary, get_history, get_fitness_progress, search_foods,
                 search_nutrition_guidelines, log_food, remove_logged_food, log_weight, log_workout,
                 log_water, create_meal_plan, save_last_plan
```

Key files: `app/agent.py` (graph and tools), `app/planner.py`, `app/store.py` (data access), `app/rag.py`,
`app/foods.py`, `app/nutrition.py`, `app/auth.py`, `app/db.py`, `frontend/static/app.js`.


### Deploy on Render (free)

1. Render dashboard → **New → Blueprint** → pick this repo (it reads `render.yaml`, Docker runtime).
2. Paste your `GOOGLE_API_KEY` when asked, then **Apply**.
3. The site is served at `https://<service>.onrender.com`. Health check: `/api/health`, AI status: `/api/status`.

The free plan sleeps after 15 minutes idle (first request takes ~1 minute) and its disk is ephemeral, so
profiles and logs reset on each redeploy or restart. Attach a Render disk or a hosted database to keep them.

A personalized fitness tracker designed for Indian dietary patterns, with a focus on accurate calorie/macronutrient estimation, healthcare-aware recommendations, and sustainable long-term tracking.

## Project overview

This repository contains the data assets and analysis used to build FitDhaba, a nutrition and fitness assistant tailored to Indian foods, meals, and health conditions.

The project currently centers on:
- Indian food nutrition data
- packaged food dataset for India
- exploratory analysis and model-building notebook(s)
- architecture and research notes

## Repository structure

```text
fitness-tracker/
├── .gitignore
├── README.md
├── docs/
│   ├── architecture.md
│   └── research.md
├── data/
│   ├── README.md
│   ├── raw/
│   │   ├── README.md
│   │   ├── Indian_Food_Nutrition_Processed.csv
│   │   └── packaged_foods_india.csv
│   └── processed/
│       └── README.md
├── notebooks/
│   ├── README.md
│   └── Indian_Foods_Combined_Analysis.ipynb
├── assets/
│   └── README.md
└── legacy/
    └── README.md
```

## What is inside

### Data
The repository stores food and nutrition records under `data/`.
- `data/raw/` holds source datasets and unprocessed files.
- `data/processed/` is reserved for cleaned, merged, or derived datasets.

### Analysis
The notebook used for analysis and prototyping lives under `notebooks/`.

### Documentation
- `docs/architecture.md` describes the overall product and system design.
- `docs/research.md` stores background research notes and documentation.

### Assets
Visuals such as architecture diagrams can live under `assets/`.

## Recommended workflow

1. Keep raw source files in `data/raw/`.
2. Clean or transform data into `data/processed/`.
3. Use notebooks in `notebooks/` for experiments and validation.
4. Keep product design, architecture, and research notes under `docs/`.
5. Avoid committing local artifacts, notebook checkpoints, or generated outputs.

## Typical use cases

- Track Indian foods by nutrient content
- Estimate calories and macros for home-cooked meals
- Use nutrition research to support health-condition-aware recommendations
- Build personalized dietary plans using food and lifestyle data

## Planning notes

This repository is currently structured as a data-science / research project and can evolve into a full application stack later.
Suggested future expansion:
- `src/` for Python modules or backend logic
- `app/` for dashboard or web app
- `tests/` for validation and QA
- `ml/` for model training modules
- `config/` for dataset or app configuration

## Quick start

1. Review the raw data in `data/raw/`.
2. Open the analysis notebook in `notebooks/`.
3. Use the architecture docs in `docs/architecture.md` to understand the system.
4. Add cleaned datasets to `data/processed/` once transformations are finalized.

## Notes

This repository is intentionally being reorganized to make the project easier to navigate, maintain, and scale as it grows.

---

For a detailed design summary, see `docs/architecture.md`.
