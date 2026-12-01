# FitDhaba

## Structure
```
backend/            FastAPI JSON API (also serves the frontend at /)
  app/
    main.py          app + CORS + router registration
    database.py       SQLite connection + schema
    foods_data.py      loads both CSVs into an in-memory food DB
    nutrition.py       BMR/TDEE/macro target rules
    schemas.py         Pydantic request models
    agent.py           LangGraph agent (retrieve -> agent <-> tools) + tools
    rag.py             ChromaDB collections: foods + nutrition knowledge
    llm.py             Gemini models with fallback
    nlp.py             Gemini quick-log parser (local_nlp.py is the no-key fallback)
    knowledge/         curated guidance indexed for RAG
    routers/
      coach.py          POST /api/coach/chat, GET /api/status, GET /api/rag/search
      profile.py        POST/GET /api/profile
      foods.py           GET /api/foods
      logs.py            POST/DELETE /api/log, GET /api/today, GET /api/history
frontend/            static single-page app, calls the API over CORS
  index.html
```

## Run the backend
```
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

Then open http://127.0.0.1:8000 (the backend serves the frontend). To serve the frontend separately,
open it with `?api=http://127.0.0.1:8000`.
