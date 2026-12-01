# Indian Diet Fitness Tracker 🥗

> **Now with an AI coach:** FitDhaba includes a LangGraph agent with RAG (ChromaDB + Gemini) that answers
> nutrition questions from the Indian food database, reads your daily log, plans meals around your targets
> and health condition, and logs food for you from plain sentences. See [Run the app](#run-the-app).

## Run the app

The app lives in `fitdhaba/`: a FastAPI backend (`fitdhaba/backend`) that also serves the single-page
frontend (`fitdhaba/frontend/index.html`).

```bash
cd fitdhaba/backend
pip install -r requirements.txt
cp .env.example .env        # add GOOGLE_API_KEY from https://aistudio.google.com/apikey
uvicorn app.main:app --reload --port 8000
# open http://127.0.0.1:8000
```

Without a key the app still works: tracking, search and a retrieval-only coach answer in offline mode.
Run the tests with `pip install pytest httpx && pytest tests`.

### Agentic AI + RAG architecture

```text
Browser (Setup · Log Food · Dashboard · History · AI Coach)
   │  /api/*
FastAPI ── profile / foods / logs routers ── SQLite (profiles, food logs)
   │
   └─ /api/coach/chat ─► LangGraph StateGraph
          START → retrieve ──► agent (Gemini + bound tools) ◄──► tools ──► END
                     │                                             │
                     ▼                                             ▼
          ChromaDB "knowledge" (nutrition,          get_my_profile, get_today_summary, get_history,
          condition & fitness guidance,             search_foods (hybrid RAG + nutrient filters),
          Gemini embeddings)                        search_nutrition_guidelines (RAG), log_food,
                                                    remove_logged_entry
          ChromaDB "foods" (1,862 dishes & packaged products with nutrient tags)
```

* **retrieve node**: always searches the knowledge base with the question plus the user's goal and health
  condition, and puts the passages into the system prompt, so answers are grounded.
* **agent node**: Gemini (`gemini-3.5-flash-lite`, falling back to `gemini-3.1-flash-lite` and
  `gemini-3.5-flash`) decides which tools to call; the loop ends when it answers without a tool call.
* **tools**: act on real data, so "I had 2 rotis and dal for lunch" is searched, matched and logged.
* **RAG**: food documents carry derived tags (high protein, iron rich, high sodium, diabetes friendly,
  vegetarian, ...). Food search combines exact name matches, vector similarity and hard nutrient filters.
  The knowledge base (`fitdhaba/backend/app/knowledge/*.md`) is embedded with `gemini-embedding-001`;
  without a key both collections use a local hashed embedding.
* The UI shows every tool call and retrieved source under "How I answered".
* **Meal planner** (`app/planner.py`, `POST /api/plan`, the "Meal Plan" tab and the agent's `create_meal_plan`
  tool): builds 1-7 day Indian plans from the profile's calorie and macro targets, goal and health condition
  plus diet (vegetarian / eggetarian / non-vegetarian), meals per day, liked and avoided foods. Each meal is
  a real combination (roti + dal + sabzi + raita, poha + chaas, ...) scaled to its calorie budget; the
  condition filters foods (sodium budget, sugar, gluten, beans) and protein-dense foods are added when the
  day falls short of the protein target. Gemini writes coach notes grounded in the knowledge base. Each meal
  can be logged in one click.

Key files: `app/agent.py` (graph + tools), `app/rag.py` (ChromaDB collections), `app/llm.py` (Gemini with
fallbacks), `app/routers/coach.py` (API), `app/nlp.py` (Gemini quick-log parser).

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
