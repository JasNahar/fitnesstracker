"""FitDhaba API + static frontend.

The JSON API lives under /api; the single-page frontend in ../../frontend is served at / so the whole
app deploys as one web service.
"""
import logging
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402

from .database import init_db  # noqa: E402
from .rag import get_rag  # noqa: E402
from .routers import coach, foods, logs, plan, profile  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"

init_db()
get_rag()  # build the vector store at startup, not on the first request

app = FastAPI(title="FitDhaba API", version="2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(profile.router)
app.include_router(foods.router)
app.include_router(logs.router)
app.include_router(coach.router)
app.include_router(plan.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "FitDhaba API"}


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FRONTEND / "index.html")
