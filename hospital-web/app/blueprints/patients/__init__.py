from flask import Blueprint

bp = Blueprint("patients", __name__)

from app.blueprints.patients import routes  # noqa: E402,F401
