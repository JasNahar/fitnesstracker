"""AI coach endpoints (LangGraph agent + RAG)."""
from fastapi import APIRouter
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from ..agent import CHAT_MEMORY, ask_coach, search_foods_impl
from ..llm import LLMS
from ..rag import get_rag

router = APIRouter(prefix="/api", tags=["coach"])


class ChatIn(BaseModel):
    user_id: str = Field("default", max_length=64)
    message: str = Field(min_length=1, max_length=1000)


@router.post("/coach/chat")
async def chat(body: ChatIn):
    """Ask the agent. Returns the answer, the tool calls it made, and the retrieved sources."""
    return await run_in_threadpool(ask_coach, body.user_id, body.message.strip())


@router.delete("/coach/chat")
def clear_chat(user_id: str = "default"):
    CHAT_MEMORY.pop(user_id, None)
    return {"ok": True}


@router.get("/rag/search")
def rag_search(q: str, kind: str = "foods", k: int = 5):
    """Inspect retrieval directly: kind=foods (hybrid food search) or kind=knowledge."""
    if kind == "knowledge":
        return get_rag().knowledge.search(q, k=max(1, min(k, 10)))
    return search_foods_impl(q, limit=k)


@router.get("/status")
def status():
    return {"agentic": bool(LLMS), "llm": [f"Gemini ({name})" for name, _ in LLMS] or ["none (fallback mode)"],
            "rag": get_rag().status(), "framework": "LangGraph"}
