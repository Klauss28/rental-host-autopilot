"""Shared template rendering. Jinja escapes everything by default; never use |safe on data."""

from datetime import date
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from ..money import format_cents

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["money"] = format_cents
templates.env.filters["day"] = lambda value: (
    f"{date.fromisoformat(value):%d %b %Y}" if value else "-"
)


def page(request: Request, name: str, status_code: int = 200, **context):
    """Render a template. Pass `error=` or `notice=` to show a message at the top."""
    return templates.TemplateResponse(request, name, context, status_code=status_code)
