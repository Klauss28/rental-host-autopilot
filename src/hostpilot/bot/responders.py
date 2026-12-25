"""Which responder is active. HOSTPILOT_BOT: claude, offline or auto (default)."""

from .. import config
from .claude import ClaudeResponder, has_credentials, model_name
from .models import Responder
from .offline import OfflineResponder


def mode() -> str:
    value = config.get("HOSTPILOT_BOT", "auto").lower()
    return value if value in ("claude", "offline", "auto") else "auto"


def uses_claude() -> bool:
    chosen = mode()
    return chosen == "claude" or (chosen == "auto" and has_credentials())


def get_responder() -> Responder:
    return ClaudeResponder() if uses_claude() else OfflineResponder()


def describe() -> str:
    """One line for the pages."""
    if uses_claude():
        return f"Claude ({model_name()})"
    if mode() == "auto":
        return "Offline canned answers (no Claude credentials found)"
    return "Offline canned answers"
