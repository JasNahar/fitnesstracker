"""Sign up, log in, account, profile (onboarding answers) and settings."""
import random
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, insert, select, update

from .. import store
from ..auth import current_user, hash_password, make_token, verify_password
from ..db import engine, users

router = APIRouter(prefix="/api", tags=["account"])
COLORS = ["#2f855a", "#2b6cb0", "#b7791f", "#c53030", "#6b46c1", "#2c7a7b", "#d53f8c", "#4a5568"]
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class SignupIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=255)
    password: str = Field(min_length=8, max_length=200)


class LoginIn(BaseModel):
    email: str
    password: str


class AccountIn(BaseModel):
    name: str | None = Field(None, max_length=120)
    current_password: str | None = None
    new_password: str | None = Field(None, min_length=8, max_length=200)


def _session(user: dict) -> dict:
    return {"token": make_token(user["id"]), "user": {k: user[k] for k in ("id", "name", "email", "avatar_color")}}


@router.post("/auth/signup")
def signup(body: SignupIn):
    email = body.email.strip().lower()
    if not EMAIL.match(email):
        raise HTTPException(422, "Please enter a valid email address.")
    with engine.begin() as con:
        if con.execute(select(users.c.id).where(users.c.email == email)).first():
            raise HTTPException(409, "An account with this email already exists. Log in instead.")
        res = con.execute(insert(users).values(email=email, name=body.name.strip(),
                                               password_hash=hash_password(body.password),
                                               avatar_color=random.choice(COLORS)))
        uid = res.inserted_primary_key[0]
    return _session({"id": uid, "name": body.name.strip(), "email": email,
                     "avatar_color": _user(uid)["avatar_color"]})


@router.post("/auth/login")
def login(body: LoginIn):
    with engine.connect() as con:
        row = con.execute(select(users).where(users.c.email == body.email.strip().lower())).mappings().first()
    if not row or not verify_password(body.password, row["password_hash"]):
        raise HTTPException(401, "Wrong email or password.")
    return _session(dict(row))


def _user(uid: int) -> dict:
    with engine.connect() as con:
        return dict(con.execute(select(users).where(users.c.id == uid)).mappings().first())


@router.get("/me")
def me(user=Depends(current_user)):
    p = store.get_profile(user["id"])
    return {"user": {k: user[k] for k in ("id", "name", "email", "avatar_color")}, **p}


@router.patch("/me")
def update_me(body: AccountIn, user=Depends(current_user)):
    values = {}
    if body.name:
        values["name"] = body.name.strip()
    if body.new_password:
        if not body.current_password or not verify_password(body.current_password, _user(user["id"])["password_hash"]):
            raise HTTPException(403, "Current password is incorrect.")
        values["password_hash"] = hash_password(body.new_password)
    if values:
        with engine.begin() as con:
            con.execute(update(users).where(users.c.id == user["id"]).values(**values))
    return {"ok": True}


@router.delete("/me")
def delete_me(user=Depends(current_user)):
    from ..db import chat_messages, food_logs, plans, profiles, water, weights, workouts

    with engine.begin() as con:
        for table in (food_logs, weights, workouts, water, plans, chat_messages, profiles):
            con.execute(delete(table).where(table.c.user_id == user["id"]))
        con.execute(delete(users).where(users.c.id == user["id"]))
    return {"ok": True}


@router.get("/me/export")
def export(user=Depends(current_user)):
    return store.export_all(user["id"])


@router.put("/profile")
def save_profile(answers: dict, user=Depends(current_user)):
    answers.setdefault("name", user["name"])
    return store.save_answers(user["id"], answers)


@router.put("/settings")
def save_settings(settings: dict, user=Depends(current_user)):
    return store.save_settings(user["id"], settings)
