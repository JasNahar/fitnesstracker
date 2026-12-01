"""FitDhaba AI coach: a multi-agent LangGraph system with RAG over the Indian food dataset and literature.

Graph (one run per user message)::

    START -> retrieve -> supervisor --> nutritionist  --+
                             ^      --> meal_planner  --+
                             |      --> food_logger   --+--> (back to supervisor)
                             |      --> fitness_coach --+
                             +--- FINISH --> finalize -> END

* ``retrieve``: loads the profile and searches the ``knowledge`` collection (ChromaDB) with the question plus
  the user's goal and conditions, so every specialist is grounded in the curated literature.
* ``supervisor``: Gemini with structured output (keyword rules as a fallback) routes to the specialist for the
  part of the request still open; a message can pass through up to three specialists.
* specialists: each is its own LangGraph subgraph (agent <-> ToolNode) with only the tools it needs.
* ``finalize``: merges the answers when more than one specialist acted.

Without GOOGLE_API_KEY a deterministic fallback answers from the same retrieval and tracking data.
"""
import json
import logging
import time
from typing import Annotated, Literal, Optional, TypedDict

from fastapi import HTTPException
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel, Field

from . import store
from .clock import today
from .foods import FOODS, FOODS_BY_ID, diet_ok, name_search, public
from .llm import LLMS, invoke_with_fallback, text_of
from .planner import generate_plan, plan_notes, plan_text
from .rag import get_rag

log = logging.getLogger("fitdhaba.agent")

MAX_STEPS = 30
MAX_TOOL_ROUNDS = 8
MEMORY_TURNS = 8

SYSTEM_PROMPT = """You are part of FitDhaba Coach, a team of AI nutrition and fitness specialists for Indian diets.

Tools let you read the user's profile, today's food log, history and fitness progress; search an Indian food
database (1,800+ home-cooked dishes and packaged products, nutrients per 100 g, with household portions);
search curated nutrition literature; log food, weight, water and workouts; and create or save meal plans.

Rules:
- Ground answers in tool results and the retrieved guidance. Quote real numbers from the database; never
  invent foods or ids. Values are per 100 g, so convert with the portion grams.
- Before recommending foods, check today's log and remaining targets.
- When the user says they ate something, search each food, pick the best match, and log it with sensible grams
  (use the food's typical portion). Say exactly what you logged.
- When they ask for a meal plan or diet suggestions, call create_meal_plan with their stated preferences (it
  already knows their profile, diet and conditions), present it day by day, and offer to save it. Call
  save_last_plan only when they ask to save it.
- Respect their diet ({diet}), conditions ({conditions}) and allergies. Add a short note to consult a doctor for
  medical decisions, but don't refuse.
- Be concise: short paragraphs or bullets in markdown. Use Indian food names.

Today: {today}
User profile: {profile}

Retrieved guidance (RAG):
{context}
"""


# --- Hybrid food retrieval ------------------------------------------------------------------------


def search_foods_impl(query: str = "", diet: str | None = None, max_calories: float | None = None,
                      min_protein: float | None = None, max_sodium: float | None = None,
                      max_sugar: float | None = None, max_carbs: float | None = None, min_iron: float | None = None,
                      min_fiber: float | None = None, source: str | None = None, gluten_free: bool = False,
                      sort_by: str | None = None, limit: int = 8) -> list[dict]:
    """Exact name matches first, then ChromaDB semantic neighbours, then hard per-100 g filters and sorting."""
    if query.strip():
        lexical = name_search(query, 40)
        seen = {f["id"] for f in lexical}
        hits = get_rag().foods.search(query, k=250)
        candidates = lexical + [FOODS_BY_ID[h["food_id"]] for h in hits if h["food_id"] not in seen]
    else:
        candidates = list(FOODS)

    def ok(f):
        return all([
            not diet or diet_ok(f, diet),
            max_calories is None or f["calories"] <= max_calories,
            min_protein is None or f["protein"] >= min_protein,
            max_sodium is None or f["sodium"] <= max_sodium,
            max_sugar is None or f["sugar"] <= max_sugar,
            max_carbs is None or f["carbs"] <= max_carbs,
            min_iron is None or f["iron"] >= min_iron,
            min_fiber is None or f["fiber"] >= min_fiber,
            not source or f["source"].lower().startswith(source.lower()[:4]),
            not gluten_free or not f["contains_gluten"],
        ])

    results = [f for f in candidates if ok(f)]
    if sort_by:
        key = sort_by.lower()
        if key in ("calories", "sodium", "sugar", "carbs", "fat"):
            results.sort(key=lambda f: f.get(key, 0))
        elif key in ("protein", "iron", "calcium", "fiber"):
            results.sort(key=lambda f: f.get(key, 0) / max(f["calories"], 1), reverse=True)
    return [public(f) for f in results[:max(1, min(int(limit), 20))]]


# --- Tools ----------------------------------------------------------------------------------------


def build_tools(uid: int) -> tuple[list, dict]:
    scratch: dict = {}
    answers = store.get_profile(uid)["answers"]
    user_diet = answers.get("diet", "non_vegetarian")

    def safe(fn):
        try:
            return fn()
        except HTTPException as exc:
            return f"Error: {exc.detail}"

    @tool
    def get_my_profile() -> str:
        """The user's profile (body, goal, diet, cuisine, conditions, allergies) and daily targets."""
        return store.profile_text(uid)

    @tool
    def get_today_summary() -> str:
        """Today's food log by meal (with entry ids), totals vs targets, calories burned, water and tips."""
        def run():
            d = store.day_summary(uid)
            meals = {m: [{"id": e["id"], "food": e["food_name"], "grams": e["grams"], "kcal": round(e["calories"])}
                         for e in es] for m, es in d["meals"].items()}
            return json.dumps({"totals": d["totals"], "remaining_kcal": d["remaining"], "burned": d["burned"],
                               "water_ml": d["water_ml"], "meals": meals, "tips": d["tips"],
                               "targets": {k: d["targets"][k] for k in ("calories", "protein", "carbs", "fat",
                                                                         "fiber", "sugar", "sodium", "water_ml")}})
        return safe(run)

    @tool
    def get_history(days: int = 7) -> str:
        """Daily nutrient totals for the last N days (max 30)."""
        return json.dumps(store.history(uid, max(1, min(int(days), 30))))

    @tool
    def get_fitness_progress() -> str:
        """Weight trend, goal markers and milestones, workouts this week, streak and badges."""
        def run():
            p = store.progress(uid)
            p.pop("calorie_history", None)
            p.pop("activities", None)
            p["weights"] = p["weights"][-10:]
            return json.dumps(p, default=str)
        return safe(run)

    @tool
    def search_foods(query: str = "", max_calories: Optional[float] = None, min_protein: Optional[float] = None,
                     max_sodium: Optional[float] = None, max_sugar: Optional[float] = None,
                     max_carbs: Optional[float] = None, min_iron: Optional[float] = None,
                     min_fiber: Optional[float] = None, source: Optional[str] = None, gluten_free: bool = False,
                     sort_by: Optional[str] = None, limit: int = 8) -> str:
        """Search the Indian food database (hybrid: name match + ChromaDB semantic search). Results respect the
        user's diet. Nutrients are per 100 g; serving_g / serving_label give the typical portion.
        query: dish name or description ("paneer", "high protein breakfast", "south indian dinner"); may be
        empty when only filtering. Filters are per 100 g. source: "home-cooked" or "packaged".
        sort_by: protein / iron / calcium / fiber (richest per kcal first) or calories / sodium / sugar / carbs
        (lowest first)."""
        found = search_foods_impl(query, user_diet, max_calories, min_protein, max_sodium, max_sugar, max_carbs,
                                  min_iron, min_fiber, source, gluten_free, sort_by, limit)
        return json.dumps(found) if found else "No foods matched. Try a simpler query or looser filters."

    @tool
    def search_nutrition_guidelines(query: str) -> str:
        """Search the curated nutrition / health-condition / fitness literature (RAG)."""
        return "\n\n".join(f"[{h['source']}] {h['text']}" for h in get_rag().knowledge.search(query, k=4))

    @tool
    def log_food(food_id: int, grams: Optional[float] = None, servings: Optional[float] = None,
                 meal: str = "snack") -> str:
        """Log a food the user ate. food_id from search_foods. Give grams, or servings of the food's typical
        portion (serving_g). meal: breakfast, lunch, snack or dinner."""
        food = FOODS_BY_ID.get(int(food_id))
        if not food:
            return f"Error: no food with id {food_id}."
        g = grams if grams else (servings or 1) * food["serving_g"]
        return safe(lambda: (lambda e: f"Logged {e['grams']:g} g {e['food_name']} for {e['meal']} "
                                       f"({round(e['calories'])} kcal, {e['protein']} g protein).")(
            store.add_log(uid, food["id"], g, meal.lower())))

    @tool
    def remove_logged_food(entry_id: int) -> str:
        """Remove a food log entry by its id (from get_today_summary)."""
        return "Removed." if store.delete_log(uid, int(entry_id)) else "No such entry."

    @tool
    def log_weight(weight_kg: float) -> str:
        """Record today's body weight in kg."""
        return safe(lambda: f"Saved {store.add_weight(uid, weight_kg)['weight_kg']} kg for today.")

    @tool
    def log_workout(activity: str, minutes: float) -> str:
        """Log exercise. activity: walking, brisk_walking, jogging, running, cycling, swimming, yoga,
        strength_training, hiit, skipping, dancing, badminton, cricket, football, household_chores, stairs."""
        w = store.add_workout(uid, activity, minutes)
        return f"Logged {w['minutes']:g} min {w['activity'].replace('_', ' ')}: about {w['calories']} kcal burned."

    @tool
    def log_water(ml: float) -> str:
        """Add water drunk today in ml (one glass is about 250 ml)."""
        return f"Water today: {round(store.add_water(uid, ml))} ml."

    @tool
    def create_meal_plan(days: int = 1, meals_per_day: Optional[int] = None, cuisine: Optional[str] = None,
                         likes: str = "", avoid: str = "", focus: str = "", use_history: bool = False) -> str:
        """Generate a personalised Indian meal plan from the user's profile, targets, diet and conditions.
        days 1-7. cuisine: e.g. "South Indian" or "North Indian, West Indian". likes / avoid: comma-separated
        foods. focus: comma-separated among high_protein, low_carb, high_fibre. use_history: base it on the
        foods they log most and the nutrients they usually miss."""
        def run():
            answers, targets = store.require_targets(uid)
            prefs = store.plan_prefs(answers)
            if cuisine:
                prefs["cuisine"] = [c.strip().title() for c in cuisine.split(",") if c.strip()]
            prefs["likes"] = ", ".join(filter(None, [prefs["likes"], likes]))
            prefs["avoid"] = ", ".join(filter(None, [prefs["avoid"], avoid]))
            prefs["focus"] = [f.strip() for f in focus.split(",") if f.strip()]
            if use_history:
                hp = store_history_prefs(uid, targets)
                prefs["favourite_ids"], prefs["focus"] = hp["favourite_ids"], prefs["focus"] + hp["focus"]
            plan = generate_plan(targets, prefs, days, meals_per_day or answers.get("meals_per_day", 4))
            scratch["plan"] = plan
            return plan_text(plan)
        return safe(run)

    @tool
    def save_last_plan(title: str) -> str:
        """Save the most recent plan from create_meal_plan to the user's Meal Plans page."""
        plan = scratch.get("plan")
        if not plan:
            return "Error: create a plan first."
        pid = store.save_plan(uid, title or "Coach plan", "custom", plan, "", "Created in chat")
        scratch["saved_plan_id"] = pid
        return f"Saved as plan #{pid} on the Meal Plans page."

    tools = [get_my_profile, get_today_summary, get_history, get_fitness_progress, search_foods,
             search_nutrition_guidelines, log_food, remove_logged_food, log_weight, log_workout, log_water,
             create_meal_plan, save_last_plan]
    return tools, scratch


def store_history_prefs(uid: int, targets: dict) -> dict:
    from datetime import timedelta

    from .planner import history_preferences

    start = (today() - timedelta(days=28)).isoformat()
    return history_preferences(store.logs_between(uid, start, today().isoformat()), targets)


# --- Multi-agent graph ----------------------------------------------------------------------------

AGENTS = {
    "nutritionist": {
        "label": "Nutritionist",
        "about": "nutrition questions: what to eat, is a food healthy, nutrients in foods, protein/sugar/salt left "
                 "today, advice for diabetes, PCOS, BP, thyroid and other conditions",
        "tools": ["get_my_profile", "get_today_summary", "get_history", "search_foods",
                  "search_nutrition_guidelines"],
        "prompt": "You are the Nutritionist. Answer food and nutrition questions using today's log, the food "
                  "database and the retrieved guidelines. Recommend specific Indian foods with portions and numbers.",
    },
    "meal_planner": {
        "label": "Meal planner",
        "about": "creating, changing or saving meal plans or diet charts for one or more days",
        "tools": ["get_my_profile", "get_history", "search_foods", "create_meal_plan", "save_last_plan"],
        "prompt": "You are the Meal Planner. Build plans with create_meal_plan using the user's stated "
                  "preferences (set use_history=true when they mention their usual food or history). Present the "
                  "plan day by day with totals vs targets, and offer to save it. Save only when asked.",
    },
    "food_logger": {
        "label": "Food logger",
        "about": "recording food or drinks the user ate or drank, water, or removing a logged entry",
        "tools": ["search_foods", "log_food", "remove_logged_food", "log_water", "get_today_summary"],
        "prompt": "You are the Food Logger. For each food the user ate, search it, pick the best match and log it "
                  "with sensible grams (use the typical portion). Then state exactly what you logged and today's "
                  "remaining calories and protein.",
    },
    "fitness_coach": {
        "label": "Fitness coach",
        "about": "exercise, workouts, weight logging, weight-loss progress, milestones, streaks and activity advice",
        "tools": ["get_my_profile", "get_fitness_progress", "log_weight", "log_workout",
                  "search_nutrition_guidelines"],
        "prompt": "You are the Fitness Coach. Log workouts and weight when the user reports them, explain "
                  "progress towards their goal milestones, and give safe, practical activity advice (WHO: 150 "
                  "active minutes a week).",
    },
}
MAX_HANDOFFS = 3

SUPERVISOR_PROMPT = """You are the supervisor of FitDhaba, a team of AI specialists for Indian diet and fitness.
Decide which specialists should handle the user's latest message, in order.

Specialists:
{roster}

Rules: use as few specialists as possible (usually one). Use several only when the message clearly has several
parts, in the order they should act (e.g. "I had 2 idli, what should I eat for dinner?" -> food_logger, then
nutritionist). Each specialist at most once."""

AgentName = Literal["nutritionist", "meal_planner", "food_logger", "fitness_coach"]


class Step(BaseModel):
    agent: AgentName
    reason: str = Field(default="", description="a few words on why this specialist")


class Route(BaseModel):
    steps: list[Step] = Field(description="1-3 specialists in the order they should act")


KEYWORDS = [
    ("food_logger", r"\b(i (had|ate|drank|have had)|log|add|record|remove|delete)\b.*|\bglass(es)? of water\b"),
    ("meal_planner", r"\b(meal plan|diet plan|diet chart|plan (for|my)|weekly plan|menu)\b"),
    ("fitness_coach", r"\b(walk|walked|ran|run|jog|gym|workout|exercise|yoga|cycling|swim|weigh|weight|kg|steps|"
                      r"progress|milestone|streak)\b"),
]


def keyword_route(text: str) -> list[dict]:
    """Rule-based supervisor, used when the LLM router is unavailable."""
    import re

    t = text.lower()
    steps = [{"agent": name, "reason": "matched keywords"} for name, pattern in KEYWORDS if re.search(pattern, t)]
    if re.search(r"\b(what|which|should|how much|is|are|can|suggest|recommend)\b.*\?|\b(dinner|lunch|breakfast) idea",
                 t) and not any(s["agent"] in ("nutritionist", "meal_planner") for s in steps):
        steps.append({"agent": "nutritionist", "reason": "matched a question"})
    return steps[:MAX_HANDOFFS] or [{"agent": "nutritionist", "reason": "general nutrition question"}]


class CoachState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    user_id: int
    profile: str
    context: str
    sources: list[dict]
    model: str
    question: str
    turn_start: int
    route: list[dict]
    queue: list[dict]
    next: str


def _retrieve(state: CoachState) -> dict:
    uid = state["user_id"]
    answers = store.get_profile(uid)["answers"]
    question = text_of(state["messages"][-1])
    query = " ".join([question, answers.get("goal", "").replace("_", " "),
                      " ".join(c.replace("_", " ") for c in answers.get("conditions", []))])
    hits = get_rag().knowledge.search(query, k=4)
    return {"profile": store.profile_text(uid), "question": question, "turn_start": len(state["messages"]) - 1,
            "route": [], "queue": [], "context": "\n\n".join(f"[{h['source']}] {h['text']}" for h in hits),
            "sources": [{"source": h["source"], "score": h["score"], "text": h["text"][:300]} for h in hits]}


def _turn(state: CoachState) -> list[BaseMessage]:
    return state["messages"][state.get("turn_start", 0):]


def _specialist_answers(state: CoachState) -> list[AIMessage]:
    return [m for m in _turn(state) if isinstance(m, AIMessage) and not m.tool_calls and m.name in AGENTS
            and text_of(m).strip()]


def _supervisor(state: CoachState) -> dict:
    """Plans the hand-offs once per message (one LLM call), then dispatches them one by one."""
    if not state.get("route"):
        roster = "\n".join(f"- {k}: {v['about']}" for k, v in AGENTS.items())
        try:
            _, decision = invoke_with_fallback(
                lambda llm: llm.with_structured_output(Route),
                [SystemMessage(SUPERVISOR_PROMPT.format(roster=roster)),
                 HumanMessage(f"User's latest message: {state['question']}")])
            seen, queue = set(), []
            for step in decision.steps:
                if step.agent not in seen:
                    seen.add(step.agent)
                    queue.append({"agent": step.agent, "reason": step.reason})
            if not queue:
                raise ValueError("empty route")
            by = "supervisor (Gemini)"
        except Exception as exc:
            log.warning("Supervisor LLM failed, using keyword routing: %s", str(exc)[:150])
            queue, by = keyword_route(state["question"]), "supervisor (rules)"
        queue = [{**q, "label": AGENTS[q["agent"]]["label"], "by": by} for q in queue[:MAX_HANDOFFS]]
    else:
        queue = state.get("queue", [])
    if not queue:
        return {"next": "FINISH", "queue": []}
    head, rest = queue[0], queue[1:]
    return {"next": head["agent"], "queue": rest, "route": [*state.get("route", []), head]}


def _make_specialist(name: str, tools: list, answers: dict):
    """One specialist = a LangGraph subgraph: agent (Gemini with its own tools) <-> ToolNode, until it answers."""
    spec = AGENTS[name]
    own = [t for t in tools if t.name in spec["tools"]]

    def agent(state: CoachState) -> dict:
        system = SystemMessage(spec["prompt"] + "\n\n" + SYSTEM_PROMPT.format(
            today=today().strftime("%A %d %B %Y"), profile=state["profile"], context=state["context"],
            diet=answers.get("diet", "not set").replace("_", " "),
            conditions=", ".join(answers.get("conditions", [])) or "none"))
        others = [m for m in _specialist_answers(state) if m.name != name]
        route = state.get("route", [])
        task = next((r.get("reason") for r in reversed(route) if r["agent"] == name), "")
        handoff = []
        if len(route) > 1 or others:
            done = "\n".join(f"- {m.name}: {text_of(m)[:400]}" for m in others) or "- nothing yet"
            handoff = [HumanMessage(
                f"This request is split between specialists. Already done:\n{done}\n\nYour part as the "
                f"{spec['label']}: {task or 'the part that matches your role'}. Do only your part, using your "
                f"tools to act on it (log, search or plan as needed), and don't repeat the others' work.")]
        rounds = sum(1 for m in _turn(state) if isinstance(m, AIMessage) and m.tool_calls and m.name == name)
        history = [m for m in state["messages"] if not (isinstance(m, AIMessage) and m.name in AGENTS
                                                        and m.name != name and not m.tool_calls)]
        if rounds >= MAX_TOOL_ROUNDS:
            model, response = invoke_with_fallback(lambda llm: llm, [system, *history, *handoff, HumanMessage(
                "Answer the user now using the tool results above. Do not call more tools.")])
            response = AIMessage(text_of(response))
        else:
            model, response = invoke_with_fallback(lambda llm: llm.bind_tools(own),
                                                   [system, *history, *handoff])
        response.name = name
        return {"messages": [response], "model": model}

    def route(state: CoachState) -> str:
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else END

    g = StateGraph(CoachState)
    g.add_node("agent", agent)
    g.add_node("tools", ToolNode(own))
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route, {"tools": "tools", END: END})
    g.add_edge("tools", "agent")
    return g.compile()


def _finalize(state: CoachState) -> dict:
    """With one specialist its answer is the reply; with several, merge them into one message."""
    answers = _specialist_answers(state)
    if len(answers) <= 1:
        return {}
    joined = "\n\n".join(f"[{AGENTS[m.name]['label']}]\n{text_of(m)}" for m in answers)
    try:
        model, merged = invoke_with_fallback(lambda llm: llm, [
            SystemMessage("Merge these specialist replies into one concise answer for the user, in markdown. Keep "
                          "every fact, number and logged item; drop repetition; don't mention the specialists."),
            HumanMessage(f"User asked: {state['question']}\n\n{joined}")])
        text = text_of(merged)
    except Exception:
        text = "\n\n".join(text_of(m) for m in answers)
    msg = AIMessage(text)
    msg.name = "supervisor"
    return {"messages": [msg]}


def build_graph(uid: int):
    """START -> retrieve -> supervisor -> {nutritionist | meal_planner | food_logger | fitness_coach} ->
    supervisor -> ... -> finalize -> END. Each specialist is its own tool-calling subgraph."""
    tools, scratch = build_tools(uid)
    answers = store.get_profile(uid)["answers"]
    g = StateGraph(CoachState)
    g.add_node("retrieve", _retrieve)
    g.add_node("supervisor", _supervisor)
    for name in AGENTS:
        g.add_node(name, _make_specialist(name, tools, answers))
        g.add_edge(name, "supervisor")
    g.add_node("finalize", _finalize)
    g.add_edge(START, "retrieve")
    g.add_edge("retrieve", "supervisor")
    g.add_conditional_edges("supervisor", lambda s: "finalize" if s["next"] == "FINISH" else s["next"],
                            {**{n: n for n in AGENTS}, "finalize": "finalize"})
    g.add_edge("finalize", END)
    return g.compile(), scratch


def _steps(messages: list[BaseMessage]) -> list[dict]:
    results = {m.tool_call_id: text_of(m) for m in messages if isinstance(m, ToolMessage)}
    return [{"agent": m.name or "", "tool": c["name"], "args": c["args"], "result": results.get(c["id"], "")[:400]}
            for m in messages if isinstance(m, AIMessage) for c in m.tool_calls]


def fallback_answer(uid: int, question: str) -> dict:
    state = _retrieve({"messages": [HumanMessage(question)], "user_id": uid})
    diet = store.get_profile(uid)["answers"].get("diet")
    foods = search_foods_impl(question, diet, limit=5)
    parts = ["**The AI model is unavailable right now, so here is what I found in the knowledge base and food "
             "database.**"]
    for hit in get_rag().knowledge.search(question, k=2):
        parts.append(f"**From {hit['source']}:** {hit['text']}")
    if foods:
        parts.append("**Matching foods:**\n" + "\n".join(
            f"- {f['name']}: {round(f['calories'] * f['serving_g'] / 100)} kcal per {f['serving_label']} "
            f"({f['serving_g']:g} g), protein {round(f['protein'] * f['serving_g'] / 100, 1)} g" for f in foods))
    agents = [{**r, "label": AGENTS[r["agent"]]["label"], "by": "supervisor (rules, offline)"}
              for r in keyword_route(question)]
    return {"answer": "\n\n".join(parts), "steps": [], "sources": state["sources"], "model": "fallback (no LLM)",
            "agents": agents}


def ask_coach(uid: int, question: str) -> dict:
    started = time.time()
    history = store.chat_history(uid, MEMORY_TURNS * 2)
    store.add_chat(uid, "user", question)
    saved_plan, plan = None, None
    if not LLMS:
        result = fallback_answer(uid, question)
    else:
        try:
            graph, scratch = build_graph(uid)
            prior = [HumanMessage(m["content"]) if m["role"] == "user" else AIMessage(m["content"]) for m in history]
            state = graph.invoke({"messages": [*prior, HumanMessage(question)], "user_id": uid},
                                 config={"recursion_limit": MAX_STEPS})
            answer = text_of(state["messages"][-1]).strip() or "I couldn't produce an answer. Please rephrase."
            result = {"answer": answer, "steps": _steps(state["messages"][len(prior):]), "sources": state["sources"],
                      "model": f"Gemini ({state.get('model', '?')})", "agents": state.get("route", [])}
            plan, saved_plan = scratch.get("plan"), scratch.get("saved_plan_id")
        except Exception as exc:
            log.exception("Agent failed, using fallback")
            result = fallback_answer(uid, question)
            result["error"] = str(exc)[:300]
    result["plan"] = plan
    result["saved_plan_id"] = saved_plan
    result["seconds"] = round(time.time() - started, 1)
    store.add_chat(uid, "assistant", result["answer"],
                   {"steps": result["steps"], "sources": result["sources"], "model": result["model"],
                    "agents": result["agents"], "seconds": result["seconds"]})
    return result


def _local_plan_request(text: str, days: int) -> dict:
    """Keyword fallback for custom plan requests when no LLM is available."""
    import re
    t = text.lower()
    out = {"days": days, "cuisine": [], "likes": [], "avoid": [], "focus": [], "diet": ""}
    m = re.search(r"(\d)\s*-?\s*day", t)
    if m:
        out["days"] = max(1, min(7, int(m.group(1))))
    m = re.search(r"(\d)\s*meals?", t)
    if m:
        out["meals_per_day"] = max(3, min(5, int(m.group(1))))
    for region in ("south", "north", "west", "east"):
        if re.search(rf"\b{region}(ern)?\b", t):
            out["cuisine"].append(f"{region.title()} Indian")
    for pat, key in (("protein", "high_protein"), ("low.?carb|keto", "low_carb"), ("fib(re|er)", "high_fibre")):
        if re.search(pat, t):
            out["focus"].append(key)
    for pat, diet in (("vegan", "vegan"), ("jain", "jain"), ("non.?veg|chicken|fish|mutton", "non_vegetarian"),
                      ("egg", "eggetarian"), ("\\bveg(etarian)?\\b", "vegetarian")):
        if re.search(pat, t):
            out["diet"] = diet
            break
    for m in re.finditer(r"\b(?:no|without|avoid|skip|hate)\s+([a-z ]+?)(?=,|\.|\band\b|\bbut\b|$)", t):
        out["avoid"].append(m.group(1).strip())
    for m in re.finditer(r"\b(?:with|include|love|like|more)\s+([a-z ]+?)(?=,|\.|\band\b|\bbut\b|$)", t):
        word = m.group(1).strip()
        if word and not re.search(r"protein|carb|fib", word):
            out["likes"].append(word)
    return out


def suggest_plan(uid: int, request: str, days: int = 3) -> dict:
    """Custom plan from a free-text request: Gemini extracts preferences, the planner builds the plan, and
    Gemini writes notes. Works without a key using the profile only."""
    from pydantic import BaseModel, Field
    default_days = days

    class PlanRequest(BaseModel):
        days: int = Field(default=default_days, description="number of days, 1-7")
        meals_per_day: int = Field(default=0, description="3, 4 or 5 only if the request states it, else 0")
        cuisine: list[str] = Field(default_factory=list,
                                   description="regions among South Indian, North Indian, West Indian, East Indian")
        likes: list[str] = Field(default_factory=list, description="dishes or ingredients to include")
        avoid: list[str] = Field(default_factory=list, description="dishes or ingredients to exclude")
        focus: list[str] = Field(default_factory=list, description="among high_protein, low_carb, high_fibre")
        diet: str = Field(default="", description="vegan, vegetarian, eggetarian, non_vegetarian or jain if stated")
        title: str = Field(default="", description="short title for the plan, max 6 words")

    answers, targets = store.require_targets(uid)
    prefs = store.plan_prefs(answers)
    parsed = None
    if LLMS and request.strip():
        try:
            _, parsed = invoke_with_fallback(lambda llm: llm.with_structured_output(PlanRequest),
                                             f"Extract meal plan preferences from this request: {request}")
        except Exception:
            parsed = None
    if parsed is None and request.strip():
        parsed = PlanRequest(**_local_plan_request(request, days))
    n_days, meals = days, answers.get("meals_per_day", 4)
    title = "Custom plan"
    if parsed:
        n_days, meals = parsed.days or days, parsed.meals_per_day or meals
        if parsed.cuisine:
            prefs["cuisine"] = parsed.cuisine
        prefs["likes"] = ", ".join(filter(None, [prefs["likes"], *parsed.likes]))
        prefs["avoid"] = ", ".join(filter(None, [prefs["avoid"], *parsed.avoid]))
        prefs["focus"] = parsed.focus
        if parsed.diet in ("vegan", "vegetarian", "eggetarian", "non_vegetarian", "jain"):
            prefs["diet"] = parsed.diet
        title = parsed.title or title
    plan = generate_plan(targets, prefs, n_days, meals)
    notes, by = plan_notes(plan, store.profile_text(uid), request)
    return {"plan": plan, "notes": notes, "notes_by": by, "title": title,
            "parsed": parsed.model_dump() if parsed else None}
