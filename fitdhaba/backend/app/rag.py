"""RAG layer: two ChromaDB collections that the agent retrieves from.

* ``foods``     one document per food (1,800+ Indian home-cooked dishes and packaged products), written
                as a short natural-language profile with nutrient tags ("high protein", "high sodium",
                "diabetes friendly", ...), so a question like "iron rich vegetarian snack" finds matches.
* ``knowledge`` the curated nutrition / health-condition / fitness guidance in ``app/knowledge/*.md``,
                split by section and chunked.

Embeddings: the knowledge base uses Gemini (``gemini-embedding-001``) when GOOGLE_API_KEY is set. The
food collection, and everything when no key is set or Gemini fails, uses a local hashed
bag-of-words embedding, so the app starts fast, works offline and doesn't burn the free embedding quota
on 1,800 documents at every cold start.
"""
import hashlib
import logging
import math
import os
import re
from pathlib import Path

import chromadb

from .foods_data import FOODS

log = logging.getLogger("fitdhaba.rag")

KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"
CHUNK_SIZE = 700
CHUNK_OVERLAP = 80
LOCAL_DIM = 1024
GEMINI_EMBED_MODEL = os.getenv("GEMINI_EMBED_MODEL", "models/gemini-embedding-001")

_client = chromadb.EphemeralClient()


def google_key() -> str | None:
    return os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")


# --- Local embedding ----------------------------------------------------------------------------

STOPWORDS = set(
    "a an the and or but if of to in on at by for with from as is are was were be been it its this that these those "
    "i you he she we they my your our their me us what which who whom where when why how do does did can could "
    "should would will there here about into than then so not no yes all any some me give suggest show tell "
    "food foods eat eating good best".split()
)


def _stem(word: str) -> str:
    for suffix in ("ies", "es", "s"):
        if len(word) > 4 and word.endswith(suffix):
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def local_embed(texts: list[str]) -> list[list[float]]:
    """Hashed unigram+bigram TF vectors, L2-normalised. Crude but deterministic and dependency-free."""
    out = []
    for text in texts:
        words = [_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS]
        vec = [0.0] * LOCAL_DIM
        for token in words + [f"{a}_{b}" for a, b in zip(words, words[1:])]:
            h = int.from_bytes(hashlib.md5(token.encode()).digest()[:4], "little")
            vec[h % LOCAL_DIM] += 1.0 if (h >> 31) & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        out.append([v / norm for v in vec])
    return out


class Embedder:
    """Gemini embeddings with automatic fallback to the local embedding."""

    def __init__(self, use_gemini: bool):
        self.name = "local-hash"
        self._gemini = None
        if use_gemini and google_key():
            try:
                from langchain_google_genai import GoogleGenerativeAIEmbeddings

                self._gemini = GoogleGenerativeAIEmbeddings(model=GEMINI_EMBED_MODEL, google_api_key=google_key())
                self.name = GEMINI_EMBED_MODEL.removeprefix("models/")
            except Exception as exc:  # pragma: no cover
                log.warning("Gemini embeddings unavailable: %s", exc)

    def documents(self, texts: list[str]) -> list[list[float]]:
        if self._gemini:
            try:
                vectors = []
                for start in range(0, len(texts), 90):
                    vectors += self._gemini.embed_documents(texts[start:start + 90])
                return vectors
            except Exception as exc:
                log.warning("Gemini embedding failed, using local embeddings: %s", exc)
                self._gemini, self.name = None, "local-hash"
        return local_embed(texts)

    def query(self, text: str) -> list[float]:
        if self._gemini:
            try:
                return self._gemini.embed_query(text)
            except Exception as exc:
                log.warning("Gemini query embedding failed, using local embeddings: %s", exc)
                # The collection was built with Gemini vectors, so a local query vector won't match:
                # rebuild with local vectors on the next call.
                raise
        return local_embed([text])[0]


# --- Documents ----------------------------------------------------------------------------------


NON_VEG = re.compile(r"\b(chicken|mutton|lamb|meat|keema|kheema|fish|prawns?|shrimps?|crab|egg|eggs|omelette|omelet|"
                     r"liver|pork|bacon|ham|beef|tuna|salmon|sardines?|mackerel|murgh|gosht|machli|anda|boti|kebab|chops|jhinga|meatballs?)\b", re.I)
SNACK_CATEGORIES = {"snacks", "biscuit", "chocolate", "sweets", "cake", "waffle", "icereames", "sunfeast"}
DRINK_WORDS = re.compile(r"\b(tea|chai|coffee|juice|lassi|milkshake|shake|soda|drink|smoothie|buttermilk|chaas|"
                         r"sherbet|sharbat|panna|soup)\b", re.I)


def food_tags(f: dict) -> list[str]:
    """Descriptive tags derived from the name and numbers, so semantic queries can match them.
    The vegetarian tag is a name-based heuristic, not a certification."""
    cal = f["calories"] or 1
    tags = ["non vegetarian" if NON_VEG.search(f["name"]) else "vegetarian"]
    if f["source"] == "Packaged":
        tags.append("packaged processed")
        if f.get("category", "").lower() in SNACK_CATEGORIES:
            tags.append("snack")
    else:
        tags.append("home cooked indian dish")
    if DRINK_WORDS.search(f["name"]) or f.get("category", "").lower() == "juice":
        tags.append("drink beverage")
    if f["protein"] * 4 / cal >= 0.20 or f["protein"] >= 15:
        tags.append("high protein")
    if cal <= 120:
        tags.append("low calorie light")
    if cal >= 400:
        tags.append("calorie dense")
    if f["fiber"] >= 5:
        tags.append("high fibre fiber")
    if f["iron"] >= 3:
        tags.append("iron rich good for anemia")
    if f["calcium"] >= 150:
        tags.append("calcium rich")
    if f["sodium"] >= 600:
        tags.append("high sodium salty avoid for hypertension")
    elif f["sodium"] <= 120:
        tags.append("low sodium good for hypertension")
    if f["sugar"] >= 15:
        tags.append("high sugar sweet avoid for diabetes")
    if f["carbs"] * 4 / cal <= 0.35 and f["sugar"] < 8:
        tags.append("low carb diabetes friendly")
    if f["fat"] * 9 / cal >= 0.5:
        tags.append("high fat")
    return tags


def food_document(f: dict) -> str:
    unit = "per 100 g" if f["source"] == "Packaged" else "per serving"
    who = f" by {f['brand']}, {f['category'].lower()}" if f.get("brand") else ""
    return (
        f"{f['name']} ({f['source'].lower()}{who}). {round(f['calories'])} kcal {unit}; protein {f['protein']} g, "
        f"carbs {f['carbs']} g, fat {f['fat']} g, fibre {f['fiber']} g, sugar {f['sugar']} g, sodium {round(f['sodium'])} mg, "
        f"calcium {round(f['calcium'])} mg, iron {f['iron']} mg. Tags: {', '.join(food_tags(f)) or 'balanced'}."
    )


def food_embedding_text(f: dict) -> str:
    """What the local embedding sees: words only, no numbers (they add noise to a bag-of-words vector)."""
    extra = f" {f.get('brand', '')} {f.get('category', '')}" if f["source"] == "Packaged" else ""
    tags = " ".join(food_tags(f))
    return f"{f['name']} {f['name']}{extra}. {tags}"


def name_matches(query: str, limit: int = 40) -> list[dict]:
    """Foods whose name contains every (stemmed) word of the query, shortest names first."""
    words = [_stem(w) for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in STOPWORDS]
    if not words or len(words) > 4:
        return []
    out = []
    for f in FOODS:
        name = f["name"].lower()
        if all(re.search(rf"\b{re.escape(w)}", name) for w in words):
            out.append(f)
    out.sort(key=lambda f: (f["source"] != "Home-cooked", len(f["name"])))
    return out[:limit]


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split on whitespace into ~size-char windows with overlap, never cutting a word."""
    text = re.sub(r"\s+", " ", text).strip()
    chunks, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            space = text.rfind(" ", start + size // 2, end)
            end = space if space > start else end
        chunks.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
        while start < len(text) and text[start - 1] != " ":
            start += 1
    return [c for c in chunks if c]


def knowledge_documents() -> list[tuple[str, dict]]:
    """Each markdown section becomes one or more chunks, prefixed with its heading for context."""
    docs = []
    for path in sorted(KNOWLEDGE_DIR.glob("*.md")):
        title = path.stem.replace("_", " ")
        for section in re.split(r"\n(?=## )", path.read_text(encoding="utf-8")):
            lines = section.strip().splitlines()
            if len(lines) < 2:
                continue
            heading, body = lines[0].lstrip("# ").strip(), "\n".join(lines[1:])
            for chunk in chunk_text(body):
                docs.append((f"{heading}: {chunk}", {"source": f"{title} / {heading}", "file": path.name}))
    return docs


# --- Store --------------------------------------------------------------------------------------


class Collection:
    def __init__(self, name: str, docs: list[tuple[str, dict]], use_gemini: bool,
                 embed_texts: list[str] | None = None):
        self.name = name
        self._docs = docs
        self._embed_texts = embed_texts
        self._use_gemini = use_gemini
        self._build(use_gemini)

    def _build(self, use_gemini: bool):
        try:
            _client.delete_collection(self.name)
        except Exception:
            pass
        self.embedder = Embedder(use_gemini)
        texts = [d for d, _ in self._docs]
        vectors = self.embedder.documents(self._embed_texts or texts)
        self.collection = _client.create_collection(self.name, embedding_function=None,
                                                    metadata={"hnsw:space": "cosine"})
        for start in range(0, len(texts), 1000):
            self.collection.add(
                ids=[f"{self.name}-{i}" for i in range(start, min(start + 1000, len(texts)))],
                documents=texts[start:start + 1000],
                embeddings=vectors[start:start + 1000],
                metadatas=[m for _, m in self._docs[start:start + 1000]],
            )
        log.info("RAG collection %s: %d docs, embeddings=%s", self.name, len(texts), self.embedder.name)

    @property
    def count(self) -> int:
        return self.collection.count()

    def search(self, query: str, k: int = 5, where: dict | None = None) -> list[dict]:
        try:
            qvec = self.embedder.query(query)
        except Exception:
            self._build(use_gemini=False)
            qvec = self.embedder.query(query)
        res = self.collection.query(query_embeddings=[qvec], n_results=min(k, self.count), where=where)
        return [
            {"text": doc, "score": round(1 - dist, 3), **meta}
            for doc, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0])
        ]


def _food_meta(f: dict) -> dict:
    return {"food_id": f["id"], "name": f["name"], "source": f["source"]}


class FoodRAG:
    """Both collections, built once at startup."""

    def __init__(self):
        self.foods = Collection("foods", [(food_document(f), _food_meta(f)) for f in FOODS], use_gemini=False,
                                embed_texts=[food_embedding_text(f) for f in FOODS])
        self.knowledge = Collection("knowledge", knowledge_documents(), use_gemini=True)

    def status(self) -> dict:
        return {
            "foods": {"documents": self.foods.count, "embedding": self.foods.embedder.name},
            "knowledge": {"documents": self.knowledge.count, "embedding": self.knowledge.embedder.name},
            "vector_store": "ChromaDB",
        }


_RAG: FoodRAG | None = None


def get_rag() -> FoodRAG:
    global _RAG
    if _RAG is None:
        _RAG = FoodRAG()
    return _RAG
