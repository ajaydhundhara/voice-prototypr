"""Task 1.1: the CRM package, its settings and its health check."""

import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from crm.api import create_app
from crm.db import async_url
from crm.settings import Settings, SettingsError

ROOT = Path(__file__).resolve().parents[2]
UNREACHABLE = "postgresql://crm@127.0.0.1:1/nothing"
LOCAL_POSTGRES = "postgresql:///postgres"


KEY = "a-signing-key-of-at-least-32-characters"


def settings(**values) -> Settings:
    return Settings(_env_file=None, **{"signing_key": KEY, "stream_listen": False, **values})


@pytest.fixture(autouse=True)
def no_crm_environment(monkeypatch):
    for name in ("CRM_DATABASE_URL", "CRM_WEB_ORIGIN", "CRM_PORT", "CRM_HOST", "CRM_SIGNING_KEY"):
        monkeypatch.delenv(name, raising=False)


def test_settings_name_every_missing_or_invalid_value():
    with pytest.raises(SettingsError, match="CRM_DATABASE_URL"):
        settings().require()
    problems = settings(
        database_url="mysql://somewhere/db", web_origin="http://crm.example.com/app", port=0
    ).missing()
    assert problems == [
        "CRM_DATABASE_URL (a postgresql:// URL)",
        "CRM_WEB_ORIGIN (exact origin, no path)",
        "CRM_PORT (1 to 65535)",
    ]
    assert settings(web_origin="http://crm.example.com", database_url=LOCAL_POSTGRES).missing() == [
        "CRM_WEB_ORIGIN (HTTPS required remotely)"
    ]
    assert settings(database_url=LOCAL_POSTGRES).missing() == []
    assert settings(database_url=LOCAL_POSTGRES, signing_key="short").missing() == [
        "CRM_SIGNING_KEY (at least 32 characters)"
    ]


def test_the_app_refuses_to_build_without_its_settings():
    with pytest.raises(SettingsError, match="CRM_DATABASE_URL"):
        create_app(settings())


def test_the_server_stops_with_a_message_naming_what_is_missing(tmp_path):
    # Run outside the repository so no .env is read.
    result = subprocess.run(
        [sys.executable, "-m", "crm.api"],
        cwd=tmp_path,
        env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    assert "CRM_DATABASE_URL" in result.stderr


def test_database_urls_get_the_async_driver():
    assert async_url("postgresql://u@h/db") == "postgresql+psycopg://u@h/db"
    assert async_url("postgres:///db") == "postgresql+psycopg:///db"
    assert async_url("postgresql+psycopg:///db") == "postgresql+psycopg:///db"


async def health(database_url: str) -> httpx.Response:
    app = create_app(settings(database_url=database_url, database_connect_timeout_s=1))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://crm.test") as client:
            return await client.get("/health")


async def test_health_reports_an_unreachable_database():
    response = await health(UNREACHABLE)
    assert response.status_code == 503
    assert response.json() == {"ok": False, "database": "unreachable"}


async def test_health_reports_a_reachable_database():
    response = await health(LOCAL_POSTGRES)
    if response.status_code == 503:
        pytest.skip(f"no PostgreSQL answering at {LOCAL_POSTGRES}")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "database": "reachable"}
