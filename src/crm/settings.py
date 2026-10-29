"""CRM settings, read from `CRM_*` environment variables and `.env`.

Settings fail closed: `require()` names every value that is missing or invalid, and nothing
starts until it passes.
"""

from typing import Literal
from urllib.parse import urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict

DATABASE_SCHEMES = {"postgresql", "postgres", "postgresql+psycopg"}


class SettingsError(RuntimeError):
    pass


def _database_url_problem(name: str, url: str) -> str | None:
    if not url:
        return name
    if urlparse(url).scheme not in DATABASE_SCHEMES:
        return f"{name} (a postgresql:// URL)"
    return None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CRM_", env_file=".env", extra="ignore")

    # PostgreSQL, connected as the CRM's application role, which cannot bypass row security.
    database_url: str = ""
    # The same database as the role that owns the tables; only migrations use it.
    migration_database_url: str = ""
    database_connect_timeout_s: int = 3
    # The exact origin the web app is served from; writes from any other origin are refused.
    web_origin: str = "http://localhost:8100"
    host: str = "127.0.0.1"
    port: int = 8100
    # Signs short-lived file links. At least 32 characters.
    signing_key: str = ""
    # Private folder for uploaded files, outside version control.
    files_dir: str = ".crm-files"
    session_idle_hours: int = 12
    session_max_days: int = 14
    # "fast" weakens password hashing so tests run quickly; never use it outside tests.
    password_hashing: Literal["standard", "fast"] = "standard"
    # The API listens for database notifications to feed the live stream.
    stream_listen: bool = True
    worker_poll_s: float = 1.0
    worker_lease_s: int = 60

    def missing(self) -> list[str]:
        missing = []
        if problem := _database_url_problem("CRM_DATABASE_URL", self.database_url):
            missing.append(problem)
        if not 1 <= self.database_connect_timeout_s <= 30:
            missing.append("CRM_DATABASE_CONNECT_TIMEOUT_S (1 to 30)")
        origin = urlparse(self.web_origin)
        if origin.scheme not in {"http", "https"} or not origin.netloc or origin.path:
            missing.append("CRM_WEB_ORIGIN (exact origin, no path)")
        elif origin.scheme == "http" and origin.hostname not in {"localhost", "127.0.0.1"}:
            missing.append("CRM_WEB_ORIGIN (HTTPS required remotely)")
        if not 1 <= self.port <= 65535:
            missing.append("CRM_PORT (1 to 65535)")
        if len(self.signing_key) < 32:
            missing.append("CRM_SIGNING_KEY (at least 32 characters)")
        if not self.files_dir:
            missing.append("CRM_FILES_DIR")
        if not (1 <= self.session_idle_hours <= 24 * 7 and 1 <= self.session_max_days <= 90):
            missing.append("CRM_SESSION_IDLE_HOURS (1 to 168) and CRM_SESSION_MAX_DAYS (1 to 90)")
        if not (0.1 <= self.worker_poll_s <= 60 and 5 <= self.worker_lease_s <= 3600):
            missing.append("CRM_WORKER_POLL_S (0.1 to 60) and CRM_WORKER_LEASE_S (5 to 3600)")
        return missing

    def require(self) -> "Settings":
        missing = self.missing()
        if missing:
            raise SettingsError("CRM settings missing or invalid: " + ", ".join(missing))
        return self

    def require_migrations(self) -> "Settings":
        if problem := _database_url_problem(
            "CRM_MIGRATION_DATABASE_URL", self.migration_database_url
        ):
            raise SettingsError("CRM settings missing or invalid: " + problem)
        return self
