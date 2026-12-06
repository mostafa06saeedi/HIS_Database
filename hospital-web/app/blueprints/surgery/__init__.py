from flask import Blueprint

bp = Blueprint("surgery", __name__)

from app.blueprints.surgery import routes  # noqa: E402,F401
