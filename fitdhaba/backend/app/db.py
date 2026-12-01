"""Database: SQLAlchemy Core over Postgres (DATABASE_URL, e.g. Render Postgres) or SQLite locally."""
import json
import os
from pathlib import Path

from sqlalchemy import (Boolean, Column, DateTime, Float, ForeignKey, Integer, MetaData, String, Table, Text,
                        UniqueConstraint, create_engine, func)


def _url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        path = os.getenv("DB_PATH") or str(Path(__file__).resolve().parent.parent / "fitdhaba.db")
        return f"sqlite:///{path}"
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


URL = _url()
engine = create_engine(URL, pool_pre_ping=True, future=True,
                       connect_args={"check_same_thread": False} if URL.startswith("sqlite") else {})
meta = MetaData()


def _fk():
    return ForeignKey("users.id", ondelete="CASCADE")


users = Table(
    "users", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("email", String(255), nullable=False, unique=True),
    Column("name", String(120), nullable=False),
    Column("password_hash", String(255), nullable=False),
    Column("avatar_color", String(16), nullable=False, default="#2f855a"),
    Column("created_at", DateTime, server_default=func.now()),
)

profiles = Table(
    "profiles", meta,
    Column("user_id", Integer, _fk(), primary_key=True),
    Column("answers", Text, nullable=False, default="{}"),   # onboarding questionnaire (JSON)
    Column("targets", Text, nullable=False, default="{}"),   # computed daily targets (JSON)
    Column("settings", Text, nullable=False, default="{}"),  # app settings: units, reminders... (JSON)
    Column("onboarded", Boolean, nullable=False, default=False),
    Column("updated_at", DateTime, server_default=func.now(), onupdate=func.now()),
)

food_logs = Table(
    "food_logs", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, _fk(), index=True, nullable=False),
    Column("day", String(10), index=True, nullable=False),
    Column("meal", String(16), nullable=False),
    Column("food_id", Integer, nullable=False),
    Column("food_name", String(255), nullable=False),
    Column("grams", Float, nullable=False),
    Column("calories", Float), Column("protein", Float), Column("carbs", Float), Column("fat", Float),
    Column("fiber", Float), Column("sugar", Float), Column("sodium", Float), Column("calcium", Float),
    Column("iron", Float),
    Column("created_at", DateTime, server_default=func.now()),
)

weights = Table(
    "weights", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, _fk(), index=True, nullable=False),
    Column("day", String(10), nullable=False),
    Column("weight_kg", Float, nullable=False),
    Column("waist_cm", Float),
    Column("note", String(255)),
    UniqueConstraint("user_id", "day", name="uq_weight_day"),
)

workouts = Table(
    "workouts", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, _fk(), index=True, nullable=False),
    Column("day", String(10), nullable=False),
    Column("activity", String(64), nullable=False),
    Column("minutes", Float, nullable=False),
    Column("calories", Float, nullable=False),
    Column("note", String(255)),
)

water = Table(
    "water", meta,
    Column("user_id", Integer, _fk(), primary_key=True),
    Column("day", String(10), primary_key=True),
    Column("ml", Float, nullable=False, default=0),
)

plans = Table(
    "plans", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, _fk(), index=True, nullable=False),
    Column("title", String(160), nullable=False),
    Column("kind", String(16), nullable=False),       # history | custom | quick
    Column("request", Text),                           # what the user asked for (custom plans)
    Column("plan", Text, nullable=False),              # JSON
    Column("notes", Text),
    Column("created_at", DateTime, server_default=func.now()),
)

chat_messages = Table(
    "chat_messages", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("user_id", Integer, _fk(), index=True, nullable=False),
    Column("role", String(16), nullable=False),
    Column("content", Text, nullable=False),
    Column("meta", Text),
    Column("created_at", DateTime, server_default=func.now()),
)

app_settings = Table(
    "app_settings", meta,
    Column("key", String(64), primary_key=True),
    Column("value", Text, nullable=False),
)


def init_db():
    meta.create_all(engine)


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def loads(text, default=None):
    try:
        return json.loads(text) if text else default
    except (TypeError, ValueError):
        return default
