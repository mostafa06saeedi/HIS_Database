"""Offline demo database (SQLite) built from the repository's sample SQL."""
from app.demo.loader import DEMO_ANCHOR, build_demo_database, ensure_demo_database

__all__ = ["DEMO_ANCHOR", "build_demo_database", "ensure_demo_database"]
