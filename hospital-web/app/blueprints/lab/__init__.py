from flask import Blueprint

bp = Blueprint("lab", __name__)

from app.blueprints.lab import routes  # noqa: E402,F401
