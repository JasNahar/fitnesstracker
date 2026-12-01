# FitDhaba: Indian Diet and Fitness Tracker 🥗

FitDhaba is a full-stack Indian diet and fitness tracker. You create an account and answer a short onboarding
questionnaire. You then get daily targets, log food from 1,821 Indian dishes and packaged foods, get meal plans
built from your own eating history or from any custom request, track weight and workouts against milestone
markers, and chat with a **multi-agent AI coach** built with **LangGraph** and **RAG** (ChromaDB + Gemini).

**Live app:** https://fitnesstracker-yziw.onrender.com

| | |
|---|---|
| Backend | FastAPI, SQLAlchemy (Postgres on Render, SQLite locally) |
| AI | LangGraph multi-agent graph (supervisor + 4 specialists), Gemini via `langchain-google-genai` |
| RAG | ChromaDB: a `foods` collection (1,821 foods) and a `knowledge` collection (ICMR, WHO and research notes, `gemini-embedding-001`) |
| Data | Stdlib pipeline that cleans and enriches two raw Indian food datasets |
| Frontend | Vanilla JS single-page app, Chart.js |
| Hosting | Docker on Render (free web service + Render Postgres) |

---

## Features

1. **Accounts.** Sign up or log in with email and password. Passwords are hashed with scrypt, and logins use
   HMAC-signed tokens. Each user sees only their own data.
2. **Onboarding questionnaire.** It asks for your age, sex, height and weight. It then asks for your goal
   (lose weight, build muscle, maintain, manage a condition, sports, eat healthier), target weight, pace and
   activity level. It also covers diet (vegetarian, eggetarian, non-vegetarian, vegan, Jain), cuisines, meals a
   day, health conditions (diabetes, PCOS, BP, thyroid, cholesterol, kidney, celiac, pregnancy and more), likes,
   dislikes and allergies. From these it calculates your calories, macros, sodium, sugar, fibre, iron, calcium,
   water and BMI.
3. **Today dashboard.** A calorie ring and macro and limit bars. You can search foods with household
   portions (1 roti, 1 katori, 1 glass), log a meal by describing it in plain words ("2 rotis and a katori of
   dal"), track water and get tips for the day.
4. **Meal plans.**
   * *From my history*: uses the foods you log most and fixes the gaps in your last 4 weeks (low protein, low
     fibre, too much sugar or salt).
   * *Custom*: ask for anything ("3-day South Indian, high protein, no paneer"). Gemini extracts your
     preferences, the planner builds the plan, and the AI writes notes on it.
   * Plans hit your calorie target within about 6% and add protein boosters when you fall short. They control
     fat and follow your diet, conditions, cuisine, likes and allergies. You can save plans and log any meal
     in one click.
5. **Fitness tracker.** A weight chart with a goal line and 25%, 50%, 75% and goal milestone markers. Workouts
   use Compendium MET values for calories, with a WHO 150-minutes-a-week bar. It also has streaks, badges and a
   4-week eating heatmap.
6. **AI coach (multi-agent).** A supervisor sends each message to the right specialist, or to several in turn.
   The chat shows which agents answered, every tool call and the retrieved sources.
7. **Account menu.** A Google-style avatar at the top right opens Profile and goals, Settings (name,
   password, light or dark theme, export all data as JSON, delete account) and Sign out.

---

## Multi-agent AI coach (LangGraph)

```mermaid
graph TD
    START([start]) --> retrieve
    retrieve --> supervisor
    supervisor -.-> nutritionist
    supervisor -.-> meal_planner
    supervisor -.-> food_logger
    supervisor -.-> fitness_coach
    nutritionist --> supervisor
    meal_planner --> supervisor
    food_logger --> supervisor
    fitness_coach --> supervisor
    supervisor -.-> finalize
    finalize --> END([end])
```

| Node | What it does | Tools |
|---|---|---|
| `retrieve` | RAG step. Searches the `knowledge` collection with the question plus the user's goal and conditions, and passes the passages to every specialist. | – |
| `supervisor` | Gemini with structured output plans which specialists handle the message and in what order. It uses one call per message, with up to 3 specialists. If the model fails it falls back to keyword rules. | – |
| 🥗 `nutritionist` | Food and nutrition questions, condition advice, what to eat next | profile, today, history, `search_foods`, `search_nutrition_guidelines` |
| 📅 `meal_planner` | Builds, explains and saves meal plans | profile, history, `search_foods`, `create_meal_plan`, `save_last_plan` |
| 📝 `food_logger` | Logs what you ate or drank, and removes entries | `search_foods`, `log_food`, `remove_logged_food`, `log_water`, today |
| 🏃 `fitness_coach` | Workouts, weight, progress and milestones | profile, `get_fitness_progress`, `log_weight`, `log_workout`, guidelines |
| `finalize` | When more than one specialist acted, merges their replies into one answer | – |

* **Each specialist is its own LangGraph subgraph** (`agent ⇄ ToolNode`) and can see only its own tools. It
  loops until it answers, capped at 8 tool rounds.
* **Hand-offs:** "I had 2 idli, what should I eat for dinner?" goes to 📝 Food logger, which logs it, then to
  🥗 Nutritionist, which sees what was logged and suggests dinner. The answers are then merged.
* **Models:** `gemini-3.5-flash-lite` first, then `gemini-3.1-flash-lite` and `gemini-3.5-flash` as
  fallbacks. A model that fails sits out for 90 seconds.
* **Memory:** the last 8 turns of each user's chat are stored in the database.
* **Offline mode:** without `GOOGLE_API_KEY`, keyword rules route the message and the coach answers from
  retrieval and the food database.

Code: `fitdhaba/backend/app/agent.py` (graph, supervisor, specialists, tools) and `app/llm.py` (Gemini
fallbacks).

## RAG

* **`foods` collection:** one document per food. Each has its name, region, diet, per-100 g nutrients,
  portion, GI band and tags (high protein, iron rich, diabetes friendly...). Food search is hybrid:
  1. Exact and alias name matches come first ("rice" finds Boiled rice, "chaas" finds salted lassi).
  2. Then ChromaDB vector neighbours.
  3. Then hard nutrient filters (for example `min_protein`, `max_sodium` and `gluten_free`), the diet filter
     and sorting.
* **`knowledge` collection:** chunked markdown in `app/knowledge/` covering Indian nutrition, health
  conditions, fitness and a literature review (ICMR-NIN 2020/2024, ICMR-INDIAB, NFHS-5, IFCT 2017, FSSAI,
  WHO sodium, sugar and activity guidance, Mifflin-St Jeor, Asian BMI cut-offs, GI, Compendium METs). It is
  embedded with `gemini-embedding-001`, or a local hashed embedding when there is no key.
* The retrieved passages ground every specialist and are shown under each coach reply.

## Indian food dataset pipeline

`python pipeline/build_dataset.py` takes `data/raw/` as input and writes `data/processed/indian_foods.csv`
(1,821 rows, all nutrients per 100 g) plus `pipeline_report.json`. The Docker build runs it as well.

| Step | What it does |
|---|---|
| Load | 1,014 home-cooked dishes (`Indian_Food_Nutrition_Processed.csv`) and 807 packaged products (`packaged_foods_india.csv`) |
| Clean | kJ to kcal (4 rows); packaged labels rescaled to per 100 g (72); implausible rows dropped (32); duplicates (9); zero-calorie rows (4); impossible soup sodium blanked (35) |
| Fix source errors | Soups with macros entered per serving rescaled to match their energy (34). Deep-fried recipes that counted all the frying oil capped at 22 g fat/100 g, based on IFCT 2017 ranges (117) |
| Enrich | Food group, region, diet type, Jain-friendly, gluten, meal slots, household serving (1 roti = 40 g, 1 katori = 150 g), FSA high fat/sugar/salt flags, GI band, protein per 100 kcal, tags |

## Targets and planner

* **Energy:** Mifflin-St Jeor BMR × activity factor. The deficit or surplus follows your goal and pace
  (7,700 kcal is about 1 kg). The floor is 1,200 kcal for women and 1,500 for men.
* **Protein:** set in g per kg by goal (ICMR-NIN 2020 RDA of 0.83 g/kg as the floor). It is lower with kidney
  disease.
* **Fat** is 25-35% of energy. Sodium is under 2,000 mg, or 1,500 mg with BP, heart or kidney disease.
  Sugar is tighter for diabetes, PCOS and fatty liver.
* **BMI** uses Asian-Indian cut-offs (overweight from 23).
* **Planner** (`app/planner.py`): each meal is a real Indian combination (staple + dal or curry + sabzi +
  raita, or poha + chaas). Dishes are ranked by protein, fibre, GI, sodium, region, likes and history. The
  planner then adds protein boosters, swaps fatty dishes for leaner ones and rescales portions to the calorie
  target.

---

## Run locally

```bash
cd fitdhaba/backend
pip install -r requirements.txt
cp .env.example .env        # add GOOGLE_API_KEY from https://aistudio.google.com/apikey (optional)
uvicorn app.main:app --reload --port 8000
# open http://127.0.0.1:8000
```

* Without `DATABASE_URL` the app uses SQLite (`DB_PATH`, default `fitdhaba/backend/fitdhaba.db`).
* Without `GOOGLE_API_KEY` everything works in offline mode, with rule-based routing and a retrieval-only coach.
* Rebuild the dataset: `python pipeline/build_dataset.py`.
* Tests (offline, using a temporary SQLite database): `pip install pytest httpx && pytest tests`.

### Environment variables

| Variable | Purpose |
|---|---|
| `GOOGLE_API_KEY` | Gemini key for the agents, the custom-plan parser and embeddings |
| `DATABASE_URL` | Postgres connection string (Render Postgres). `postgres://` URLs are accepted |
| `SECRET_KEY` | Signs login tokens. If empty, one is generated and stored in the database |
| `APP_TIMEZONE` | Default `Asia/Kolkata`, used for "today" |
| `FOOD_DATA_DIR` | Where `processed/indian_foods.csv` lives (Docker: `/app/data`) |

## Deploy on Render

1. Create a **Web Service** from this repo with the Docker runtime and the free plan, or use **New >
   Blueprint**, which reads `render.yaml`.
2. Create a **Render Postgres** database and paste its connection string as `DATABASE_URL`.
3. Add `GOOGLE_API_KEY`.
4. Deploy. If a push doesn't trigger a deploy, use **Manual Deploy > Deploy latest commit**.
5. Check `/api/status`. It should show `"agentic": true`, `"architecture": "multi-agent ..."` and
   `"database": "postgres"`.

## API overview

| Area | Endpoints |
|---|---|
| Accounts | `POST /api/auth/signup`, `POST /api/auth/login`, `GET/PATCH/DELETE /api/me`, `GET /api/me/export`, `PUT /api/profile`, `PUT /api/settings` |
| Tracking | `GET /api/foods?q=`, `GET /api/foods/{id}`, `POST /api/log`, `DELETE /api/log/{id}`, `POST /api/log/parse`, `GET /api/today`, `GET /api/history`, `POST /api/water`, `POST/DELETE /api/weight`, `POST/DELETE /api/workouts`, `GET /api/progress` |
| Plans and coach | `POST /api/plans/from-history`, `POST /api/plans/custom`, `GET/POST /api/plans`, `GET/DELETE /api/plans/{id}`, `POST /api/coach/chat`, `GET/DELETE /api/coach/history`, `GET /api/rag/search`, `GET /api/status` |

## Repository structure

```text
fitnesstracker/
├── Dockerfile, render.yaml          # Render deployment (Docker, free plan)
├── data/
│   ├── raw/                         # source CSVs (home-cooked dishes, packaged foods)
│   └── processed/                   # indian_foods.csv + pipeline_report.json (generated)
├── pipeline/build_dataset.py        # cleaning + enrichment pipeline
├── fitdhaba/
│   ├── backend/app/
│   │   ├── main.py                  # FastAPI app, serves the SPA
│   │   ├── routers/                 # account.py, tracking.py, coach.py
│   │   ├── agent.py                 # LangGraph multi-agent coach + tools
│   │   ├── rag.py                   # ChromaDB collections and embeddings
│   │   ├── llm.py                   # Gemini models with fallbacks
│   │   ├── planner.py               # meal planner
│   │   ├── nutrition.py             # targets (BMR, macros, limits, BMI)
│   │   ├── store.py, db.py, auth.py # data access, tables, accounts
│   │   ├── foods.py                 # processed dataset + search
│   │   └── knowledge/               # RAG source documents
│   └── frontend/                    # index.html, static/app.js, static/app.css
├── tests/test_app.py                # offline test suite
├── notebooks/                       # original exploratory analysis
└── docs/                            # architecture and research notes
```

## Credits

The original dataset, notebook and research come from the FitDhaba project (ashutoshsinghd7/fitness-tracker).
FitDhaba gives general guidance based on ICMR-NIN and WHO. It is not medical advice.
