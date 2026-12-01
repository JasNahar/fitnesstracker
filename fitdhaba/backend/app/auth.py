"""Accounts: scrypt password hashes and HMAC-signed bearer tokens (no extra dependencies).

The signing key comes from SECRET_KEY, or is generated once and stored in the database, so tokens stay
valid across restarts without any manual secret setup.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import insert, select

from .db import app_settings, engine, users

TOKEN_TTL = 30 * 24 * 3600
_bearer = HTTPBearer(auto_error=False)
_key: bytes | None = None


def _secret() -> bytes:
    global _key
    if _key:
        return _key
    env = os.getenv("SECRET_KEY")
    if env:
        _key = env.encode()
        return _key
    with engine.begin() as con:
        row = con.execute(select(app_settings.c.value).where(app_settings.c.key == "secret_key")).first()
        if row:
            _key = row[0].encode()
        else:
            value = secrets.token_urlsafe(48)
            con.execute(insert(app_settings).values(key="secret_key", value=value))
            _key = value.encode()
    return _key


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
        check = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(check.hex(), digest)
    except ValueError:
        return False


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(user_id: int) -> str:
    payload = _b64(json.dumps({"uid": user_id, "exp": int(time.time()) + TOKEN_TTL}).encode())
    sig = _b64(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def read_token(token: str) -> int | None:
    try:
        payload, sig = token.split(".")
        expected = _b64(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        data = json.loads(_unb64(payload))
        return int(data["uid"]) if data["exp"] > time.time() else None
    except (ValueError, KeyError):
        return None


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer)) -> dict:
    uid = read_token(creds.credentials) if creds else None
    if not uid:
        raise HTTPException(401, "Please log in.")
    with engine.connect() as con:
        row = con.execute(select(users).where(users.c.id == uid)).mappings().first()
    if not row:
        raise HTTPException(401, "Account not found. Please log in again.")
    user = dict(row)
    user.pop("password_hash", None)
    return user
