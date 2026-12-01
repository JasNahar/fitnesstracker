"""FitDhaba: FastAPI API under /api plus the single-page frontend at /."""
import logging
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from .db import init_db  # noqa: E402
from .rag import get_rag  # noqa: E402
from .routers import account, coach, tracking  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"

init_db()
get_rag()  # build the vector store at startup, not on the first request

app = FastAPI(title="FitDhaba API", version="3.0")
app.include_router(account.router)
app.include_router(tracking.router)
app.include_router(coach.router)


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "FitDhaba"}


app.mount("/static", StaticFiles(directory=FRONTEND / "static"), name="static")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str = ""):
    return FileResponse(FRONTEND / "index.html")
