"""FitDhaba AI coach: a LangGraph agent with RAG.

Graph (one run per user message)::

    START -> retrieve -> agent <-> tools
                           |
                           v
                          END

* ``retrieve`` always runs first: it pulls the user's profile and searches the ``knowledge`` collection
  (ChromaDB) with the question plus the user's goal and health condition, so every answer is grounded
  in the curated guidance.
* ``agent`` is Gemini with tools bound. It decides which tools to call (look up foods via RAG, read
  today's intake, log a meal, ...), and the loop continues until it answers without a tool call.
* ``tools`` executes the calls. Tools act on the user's real data (SQLite), so the coach can log
  meals for you, not only talk about them.

Without GOOGLE_API_KEY a deterministic fallback answers from the same retrieval and tracking data.
"""
import json
import logging
import time
from typing import Annotated, Optional, TypedDict

from fastapi import HTTPException
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode

from .clock import today
from .database import get_db
from .foods_data import FOODS_BY_ID
from .llm import LLMS, invoke_with_fallback, text_of
from .planner import generate_plan, plan_text
from .rag import get_rag, name_matches
from .routers.logs import history as history_view
from .routers.logs import log_food as log_food_view
from .routers.logs import today_summary
from .schemas import LogIn

log = logging.getLogger("fitdhaba.agent")

MAX_STEPS = 30           # LangGraph recursion limit (each tool round trip is two steps)
MAX_TOOL_ROUNDS = 8      # after this many tool rounds the agent must answer
MEMORY_TURNS = 6         # previous chat messages sent back to the model
CHAT_MEMORY: dict[str, list[tuple[str, str]]] = {}

SYSTEM_PROMPT = """You are FitDhaba Coach, an AI nutrition and fitness coach for Indian diets.

You can use tools to read the user's profile and today's food log, look up foods in an Indian food
database (1,800+ home-cooked dishes and packaged products), search curated nutrition guidance, and log
foods for the user.

Rules:
- Ground answers in tool results and the retrieved guidance below. Quote real numbers (kcal, grams, mg)
  from the database rather than guessing. Never invent foods or food ids.
- Before recommending foods, check what the user has already eaten today and what is remaining.
- When the user asks for a meal plan or diet plan (for a day or a week), ALWAYS call create_meal_plan with
  their preferences (diet type, days, meals per day, foods to avoid or include) instead of inventing one.
  Present it day by day, meal by meal, with servings and kcal, then the daily totals against the targets and
  2-3 tips for their goal and condition. Default to vegetarian unless they said otherwise or ate meat.
- When the user says they ate something ("I had 2 rotis and dal for lunch"), find each food with
  search_foods, pick the best match, and call log_food. Say exactly what you logged.
- Respect the user's health condition (for example sodium for hypertension, sugar and carbs for diabetes,
  gluten for celiac). Add a short note to consult a doctor for medical decisions, but do not refuse.
- Prefer Indian foods and practical swaps. Keep answers concise: short paragraphs or bullet points,
  using markdown. Mention food names exactly as in the database.

Today's date: {today}

User profile:
{profile}

Retrieved nutrition guidance (RAG):
{context}
"""


class CoachState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    user_id: str
    profile: str
    context: str
    sources: list[dict]
    model: str


# --- Tools ----------------------------------------------------------------------------------------


def _profile(user_id: str) -> Optional[dict]:
    row = get_db().execute("SELECT * FROM profile WHERE user_id=?", (user_id,)).fetchone()
    return dict(row) if row else None


def _profile_text(p: Optional[dict]) -> str:
    if not p:
        return "No profile set up yet. Ask the user to fill in the Setup tab for personalised targets."
    return (
        f"{p['age']} y/o {p['gender']}, {p['weight']} kg, {p['height']} cm, activity {p['activity']}, "
        f"goal {p['goal'].replace('_', ' ')}, health condition {p['condition'].replace('_', ' ')}. "
        f"Daily targets: {p['target_cal']} kcal, protein {p['target_protein']} g, carbs {p['target_carb']} g, "
        f"fat {p['target_fat']} g, sodium under {p['target_sodium']} mg, calcium {p['target_calcium']} mg, "
        f"iron {p['target_iron']} mg."
    )


def _compact_food(f: dict) -> dict:
    keep = ("id", "name", "source", "brand", "calories", "protein", "carbs", "fat", "fiber", "sugar",
            "sodium", "calcium", "iron")
    out = {k: f[k] for k in keep if k in f and f[k] not in ("", None)}
    out["unit"] = "per 100 g" if f["source"] == "Packaged" else "per serving"
    return out


def search_foods_impl(query: str = "", max_calories: float | None = None, min_protein: float | None = None,
                      max_sodium: float | None = None, max_sugar: float | None = None,
                      max_carbs: float | None = None, min_iron: float | None = None,
                      min_calcium: float | None = None, min_fiber: float | None = None,
                      source: str | None = None, vegetarian_only: bool = False,
                      sort_by: str | None = None, limit: int = 8) -> list[dict]:
    """Hybrid retrieval: semantic search in ChromaDB, then hard nutrient filters, then optional sort."""
    from .rag import NON_VEG

    rag = get_rag()
    if query.strip():
        # Exact name matches first (fast path for "roti", "palak paneer"), then semantic neighbours.
        lexical = name_matches(query)
        hits = rag.foods.search(query, k=250)
        seen = {f["id"] for f in lexical}
        candidates = lexical + [FOODS_BY_ID[h["food_id"]] for h in hits if h["food_id"] not in seen]
    else:
        candidates = list(FOODS_BY_ID.values())

    def ok(f: dict) -> bool:
        checks = [
            max_calories is None or f["calories"] <= max_calories,
            min_protein is None or f["protein"] >= min_protein,
            max_sodium is None or f["sodium"] <= max_sodium,
            max_sugar is None or f["sugar"] <= max_sugar,
            max_carbs is None or f["carbs"] <= max_carbs,
            min_iron is None or f["iron"] >= min_iron,
            min_calcium is None or f["calcium"] >= min_calcium,
            min_fiber is None or f["fiber"] >= min_fiber,
            not source or f["source"].lower().startswith(source.lower()[:4]),
            not vegetarian_only or not NON_VEG.search(f["name"]),
        ]
        return all(checks)

    results = [f for f in candidates if ok(f)]
    if sort_by:
        key = sort_by.lower().replace("_per_calorie", "")
        if key.startswith("-"):
            results.sort(key=lambda f: f.get(key[1:], 0))
        elif key in ("calories", "sodium", "sugar", "carbs", "fat"):
            results.sort(key=lambda f: f.get(key, 0))  # "sort by sodium" means lowest first
        elif key in ("protein", "iron", "calcium", "fiber"):
            results.sort(key=lambda f: f.get(key, 0) / max(f["calories"], 1), reverse=True)
    return [_compact_food(f) for f in results[:max(1, min(limit, 20))]]


def build_tools(user_id: str) -> list:
    @tool
    def get_my_profile() -> str:
        """Get the user's profile (age, weight, goal, health condition) and daily nutrition targets."""
        return _profile_text(_profile(user_id))

    @tool
    def get_today_summary() -> str:
        """Get what the user has eaten today: totals, remaining calories, each logged entry (with entry ids),
        rule-based tips and the targets."""
        try:
            data = today_summary(user_id)
        except HTTPException as exc:
            return f"Error: {exc.detail}"
        data.pop("suggestions", None)
        t = data.pop("targets")
        data["targets"] = {k: t[k] for k in t if k.startswith("target_")}
        data["entries"] = [{k: (round(v, 1) if isinstance(v, float) else v) for k, v in e.items()
                            if k in ("id", "food_name", "qty", "meal", "calories", "protein", "carbs", "fat", "sodium")}
                           for e in data["entries"]]
        return json.dumps(data)

    @tool
    def get_history(days: int = 7) -> str:
        """Get daily nutrient totals for the last N days (max 30) to spot trends."""
        return json.dumps(history_view(user_id, max(1, min(days, 30))))

    @tool
    def search_foods(query: str = "", max_calories: Optional[float] = None, min_protein: Optional[float] = None,
                     max_sodium: Optional[float] = None, max_sugar: Optional[float] = None,
                     max_carbs: Optional[float] = None, min_iron: Optional[float] = None,
                     min_calcium: Optional[float] = None, min_fiber: Optional[float] = None,
                     source: Optional[str] = None, vegetarian_only: bool = False,
                     sort_by: Optional[str] = None, limit: int = 8) -> str:
        """Search the Indian food database (RAG over ChromaDB) and return matching foods with nutrients and ids.

        query: dish name or description, e.g. "paneer", "high protein breakfast", "iron rich snack". Can be empty
            when only filtering.
        max_/min_ filters: hard limits on calories, protein (g), sodium (mg), sugar (g), carbs (g), iron (mg),
            calcium (mg), fiber (g).
        source: "home-cooked" or "packaged".
        vegetarian_only: exclude dishes with meat, fish or egg in the name.
        sort_by: "protein", "iron", "calcium" or "fiber" (richest per calorie first) or "calories", "sodium",
            "sugar", "carbs" (lowest first).
        """
        found = search_foods_impl(query, max_calories, min_protein, max_sodium, max_sugar, max_carbs, min_iron,
                                  min_calcium, min_fiber, source, vegetarian_only, sort_by, limit)
        return json.dumps(found) if found else "No foods matched. Try a simpler query or looser filters."

    @tool
    def search_nutrition_guidelines(query: str) -> str:
        """Search curated nutrition, health-condition and fitness guidance (RAG) for facts to cite."""
        hits = get_rag().knowledge.search(query, k=4)
        return "\n\n".join(f"[{h['source']}] {h['text']}" for h in hits)

    @tool
    def log_food(food_id: int, quantity: float = 1.0, meal: str = "snack") -> str:
        """Log a food the user ate. food_id must come from search_foods. quantity = number of servings
        (or units of 100 g for packaged foods). meal is one of breakfast, lunch, dinner, snack."""
        meal = meal.lower() if meal.lower() in ("breakfast", "lunch", "dinner", "snack") else "snack"
        food = FOODS_BY_ID.get(int(food_id))
        if not food:
            return f"Error: no food with id {food_id}. Use search_foods first."
        try:
            data = log_food_view(LogIn(user_id=user_id, food_id=int(food_id), qty=float(quantity), meal=meal))
        except HTTPException as exc:
            return f"Error: {exc.detail}"
        return (f"Logged {quantity} x {food['name']} for {meal} "
                f"({round(food['calories'] * float(quantity))} kcal). Today's total is now "
                f"{data['consumed']['calories']} kcal, {data['remaining_calories']} kcal remaining.")

    @tool
    def remove_logged_entry(entry_id: int) -> str:
        """Remove a food log entry by its entry id (from get_today_summary)."""
        with get_db() as con:
            n = con.execute("DELETE FROM logs WHERE id=? AND user_id=?", (int(entry_id), user_id)).rowcount
        return "Removed." if n else "No such entry."

    @tool
    def create_meal_plan(days: int = 1, meals_per_day: int = 4, diet: str = "vegetarian", avoid: str = "",
                         likes: str = "") -> str:
        """Generate a personalised Indian meal plan from the user's profile (calorie and macro targets, goal,
        health condition) and preferences. days: 1-7. meals_per_day: 3, 4 or 5. diet: vegetarian,
        eggetarian or non_vegetarian. avoid / likes: comma-separated foods or ingredients."""
        profile = _profile(user_id)
        if not profile:
            return "Error: no profile yet. Ask the user to fill in the Setup tab first."
        plan = generate_plan(profile, days, meals_per_day, diet.lower().replace("-", "_").replace(" ", "_"),
                             avoid, likes)
        return plan_text(plan)

    return [get_my_profile, get_today_summary, get_history, search_foods, search_nutrition_guidelines, log_food,
            remove_logged_entry, create_meal_plan]


# --- Graph ----------------------------------------------------------------------------------------


def _retrieve(state: CoachState) -> dict:
    profile = _profile(state["user_id"])
    question = text_of(state["messages"][-1])
    query = question
    if profile:
        query += f" {profile['goal'].replace('_', ' ')}"
        if profile["condition"] != "none":
            query += f" {profile['condition'].replace('_', ' ')}"
    hits = get_rag().knowledge.search(query, k=4)
    context = "\n\n".join(f"[{h['source']}] {h['text']}" for h in hits)
    sources = [{"source": h["source"], "score": h["score"], "text": h["text"][:300]} for h in hits]
    return {"profile": _profile_text(profile), "context": context, "sources": sources}


def build_graph(user_id: str):
    tools = build_tools(user_id)

    def agent(state: CoachState) -> dict:
        system = SystemMessage(SYSTEM_PROMPT.format(today=today().strftime("%A %d %B %Y"),
                                                    profile=state["profile"], context=state["context"]))
        rounds = sum(1 for m in state["messages"] if isinstance(m, AIMessage) and m.tool_calls)
        if rounds >= MAX_TOOL_ROUNDS:  # enough research: force a final answer without tools
            model, response = invoke_with_fallback(lambda llm: llm, [system, *state["messages"], HumanMessage(
                "Answer the user now using the tool results above. Do not call more tools.")])
            response = AIMessage(text_of(response))
        else:
            model, response = invoke_with_fallback(lambda llm: llm.bind_tools(tools), [system, *state["messages"]])
        return {"messages": [response], "model": model}

    def route(state: CoachState) -> str:
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else END

    graph = StateGraph(CoachState)
    graph.add_node("retrieve", _retrieve)
    graph.add_node("agent", agent)
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "retrieve")
    graph.add_edge("retrieve", "agent")
    graph.add_conditional_edges("agent", route, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile()


def _steps(messages: list[BaseMessage]) -> list[dict]:
    """Agent trace for the UI: each tool call with its arguments and a preview of the result."""
    results = {m.tool_call_id: text_of(m) for m in messages if isinstance(m, ToolMessage)}
    steps = []
    for m in messages:
        if isinstance(m, AIMessage):
            for call in m.tool_calls:
                steps.append({"tool": call["name"], "args": call["args"],
                              "result": results.get(call["id"], "")[:400]})
    return steps


def _history_messages(user_id: str) -> list[BaseMessage]:
    turns = CHAT_MEMORY.get(user_id, [])[-MEMORY_TURNS:]
    return [HumanMessage(t) if role == "user" else AIMessage(t) for role, t in turns]


def _remember(user_id: str, question: str, reply: str):
    turns = CHAT_MEMORY.setdefault(user_id, [])
    turns += [("user", question), ("assistant", reply)]
    del turns[:-MEMORY_TURNS * 2]
    if len(CHAT_MEMORY) > 500:
        CHAT_MEMORY.pop(next(iter(CHAT_MEMORY)))


def fallback_answer(user_id: str, question: str) -> dict:
    """No LLM configured (or all models failed): answer from retrieval + tracking data only."""
    state = _retrieve({"messages": [HumanMessage(question)], "user_id": user_id})
    foods = search_foods_impl(question, limit=5)
    parts = ["**AI model unavailable, so here is what I found in the knowledge base and food database.**"]
    for hit in get_rag().knowledge.search(question, k=2):
        parts.append(f"**From {hit['source']}:** {hit['text']}")
    if foods:
        parts.append("**Matching foods:**\n" + "\n".join(
            f"- {f['name']}: {round(f['calories'])} kcal, protein {f['protein']} g ({f['unit']})" for f in foods))
    try:
        data = today_summary(user_id)
        parts.append(f"**Today:** {data['consumed']['calories']} kcal eaten, {data['remaining_calories']} kcal remaining.")
    except HTTPException:
        pass
    steps = [{"tool": "search_nutrition_guidelines", "args": {"query": question}, "result": ""},
             {"tool": "search_foods", "args": {"query": question}, "result": json.dumps(foods)[:400]}]
    return {"answer": "\n\n".join(parts), "steps": steps, "sources": state["sources"], "model": "fallback (no LLM)"}


def ask_coach(user_id: str, question: str) -> dict:
    started = time.time()
    if not LLMS:
        result = fallback_answer(user_id, question)
    else:
        try:
            graph = build_graph(user_id)
            state = graph.invoke(
                {"messages": [*_history_messages(user_id), HumanMessage(question)], "user_id": user_id},
                config={"recursion_limit": MAX_STEPS},
            )
            final = state["messages"][-1]
            answer = text_of(final).strip() or "I couldn't produce an answer. Please try rephrasing."
            new = state["messages"][len(_history_messages(user_id)):]
            result = {"answer": answer, "steps": _steps(new), "sources": state["sources"],
                      "model": f"Gemini ({state.get('model', '?')})"}
        except Exception as exc:
            log.exception("Agent failed, using fallback")
            result = fallback_answer(user_id, question)
            result["error"] = str(exc)[:300]
    _remember(user_id, question, result["answer"])
    result["seconds"] = round(time.time() - started, 1)
    return result
