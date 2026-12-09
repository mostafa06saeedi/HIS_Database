"""
Backend awareness.

The real deployment is SQL Server, where the T-SQL triggers from
triggers.sql / phase2_triggers.sql keep bed status, alerts and running
totals correct. The offline demo runs on SQLite, which can't execute those
triggers - so the app re-creates their effect in Python, but *only* there.
Doing it on SQL Server as well would double-apply (e.g. inventory reduced
twice) or trip the triggers' own validation.
"""
import re

from app.extensions import db


def is_sql_server():
    return db.engine.dialect.name == "mssql"


def mirror_triggers():
    """True when the app must reproduce trigger side-effects itself."""
    return not is_sql_server()


def backend_label():
    return "SQL Server" if is_sql_server() else "SQLite demo"


def db_error_message(exc, fallback="The database rejected this change."):
    """Extract the human-readable RAISERROR text from a pyodbc error."""
    raw = str(getattr(exc, "orig", None) or exc)
    marker = "[SQL Server]"
    if marker in raw:
        message = raw.rsplit(marker, 1)[1]
        message = re.split(r"\s\(\d+\)", message)[0]
        message = message.strip(" '\")")
        return message or fallback
    return fallback
