import pytest
from fastapi.testclient import TestClient

from hostpilot import demo
from hostpilot.app import create_app
from hostpilot.db import connect


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch, tmp_path):
    """Every test: its own database, a fixed day, no credentials from the real machine."""
    for name in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_PROFILE",
        "EASYPOS_TOKEN",
        "EASYPOS_APP",
        "WHATSAPP_VERIFY_TOKEN",
        "WHATSAPP_APP_SECRET",
        "HOSTPILOT_MODEL",
        "HOSTPILOT_PROVIDER",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOSTPILOT_DB", str(tmp_path / "test.db"))
    monkeypatch.setenv("HOSTPILOT_TODAY", "2026-12-26")
    monkeypatch.setenv("HOSTPILOT_BOT", "offline")


@pytest.fixture
def db():
    conn = connect()
    yield conn
    conn.close()


@pytest.fixture
def demo_db(db):
    demo.fill(db)
    return db


@pytest.fixture
def client():
    """A browser on the dashboard: sends the Origin header that changing requests need."""
    with TestClient(
        create_app(), base_url="http://localhost", headers={"origin": "http://localhost"}
    ) as test_client:
        yield test_client
