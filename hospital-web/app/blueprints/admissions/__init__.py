from flask import Blueprint

bp = Blueprint("admissions", __name__)

from app.blueprints.admissions import routes  # noqa: E402,F401
