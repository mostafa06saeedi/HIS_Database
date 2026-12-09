"""
Central configuration.

Everything sensitive comes from environment variables (see .env.example);
never hard-code credentials here.

Two ways to run the console:

* **Live** - point DATABASE_URL at the team's SQL Server instance (the same
  database built from schemas.sql + phase2_schemas.sql in SSMS). The T-SQL
  triggers do the enforcement and the app only reads/writes rows.
* **Demo** - leave DATABASE_URL unset. The app creates a local SQLite file
  and fills it from the repository's own sample.sql + phase2_sample.sql, so
  the whole UI can be explored offline with realistic data.
"""
import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent      # .../hospital-web
REPO_ROOT = BASE_DIR.parent                             # repository root (SQL scripts)

load_dotenv(BASE_DIR / ".env")
load_dotenv()  # also honour a .env in the current working directory


def env_flag(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-key-change-me")

    # Example (SQL Server Express over ODBC Driver 17/18):
    # DATABASE_URL=mssql+pyodbc:///?odbc_connect=DRIVER%3D%7BODBC+Driver+17+for+SQL+Server%7D%3B...
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL") or (
        "sqlite:///" + str(BASE_DIR / "demo.db")
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,  # avoids stale-connection errors over VPN links
    }

    # Demo database (SQLite only): build + seed automatically on first start.
    DEMO_AUTOSEED = env_flag("DEMO_AUTOSEED", True)
    DEMO_SQL_DIR = os.environ.get("DEMO_SQL_DIR", str(REPO_ROOT))

    # Authentication. LOGIN_DISABLED=1 signs every request in as a Manager;
    # handy for screenshots and quick local hacking, never for a shared server.
    LOGIN_DISABLED = env_flag("LOGIN_DISABLED", False)
    # With LOGIN_DISABLED, browse as a specific UserAccount instead (e.g. laura.young).
    DEV_LOGIN_AS = os.environ.get("DEV_LOGIN_AS") or None

    HOSPITAL_NAME = os.environ.get("HOSPITAL_NAME", "HIS Ops Console")
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)  # one clinical shift
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    WTF_CSRF_TIME_LIMIT = None
    SEND_FILE_MAX_AGE_DEFAULT = 7 * 24 * 3600  # static files are versioned, cache them
    PAGE_SIZE = 25
