"""Settings. Everything comes from environment variables, read when needed."""

import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("Europe/Tirane")


def get(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def db_path() -> Path:
    return Path(get("HOSTPILOT_DB", "data/hostpilot.db"))


def now() -> datetime:
    return datetime.now(TIMEZONE)


def today() -> date:
    fixed = get("HOSTPILOT_TODAY")
    return date.fromisoformat(fixed) if fixed else now().date()
