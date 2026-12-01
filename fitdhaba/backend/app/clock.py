"""App-local time. Defaults to India time so "today" matches the user's day, not the server's UTC day."""
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.getenv("APP_TIMEZONE", "Asia/Kolkata"))


def now() -> datetime:
    return datetime.now(TZ).replace(tzinfo=None)


def today() -> date:
    return now().date()
