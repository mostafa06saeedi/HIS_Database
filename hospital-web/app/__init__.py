import logging
from datetime import datetime

import click
from flask import Flask, g, render_template, request

from app.config import Config
from app.extensions import csrf, db

BLUEPRINTS = [
    # (module, url_prefix)
    ("main", ""),
    ("auth", "/auth"),
    ("dashboard", ""),
    ("patients", "/patients"),
    ("admissions", "/admissions"),
    ("appointments", "/appointments"),
    ("lab", "/lab"),
    ("pharmacy", "/pharmacy"),
    ("inventory", "/inventory"),
    ("financial", "/financial"),
    ("staff", "/staff"),
    ("iot", "/iot"),
    # Phase 2 — analytics & smart care
    ("followups", "/followups"),
    ("surgery", "/surgery"),
    ("safety", "/safety"),
    ("reports", "/reports"),
    # Self-service & administration
    ("portal", "/portal"),
    ("users", "/users"),
]


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    db.init_app(app)
    csrf.init_app(app)

    from app import ui
    ui.register(app)

    with app.app_context():
        from app import models  # noqa: F401  (registers all mappers)

        if db.engine.dialect.name == "sqlite":
            from app.demo import ensure_demo_database
            try:
                if ensure_demo_database(app):
                    app.logger.info("Demo database created from the repository's sample SQL.")
            except Exception:  # pragma: no cover - never block start-up on demo data
                logging.getLogger(__name__).exception("Could not build the demo database")

    register_blueprints(app)
    register_hooks(app)
    register_errors(app)
    register_cli(app)
    return app


def register_blueprints(app):
    import importlib

    for module_name, prefix in BLUEPRINTS:
        module = importlib.import_module(f"app.blueprints.{module_name}")
        app.register_blueprint(module.bp, url_prefix=prefix or None)


def register_hooks(app):
    from app.auth import ROLE_STYLE, enforce_access, load_current_user
    from app.navigation import build_nav, page_title_for

    @app.before_request
    def _auth():
        load_current_user()
        return enforce_access()

    def _badges():
        if getattr(g, "_badges", None) is not None:
            return g._badges
        badges = {}
        if g.get("user") is not None and g.user.is_staff:
            from app.models import Prescription, Storage, SurgeryRecord
            from app.models.inventory import LOW_STOCK_THRESHOLD
            from app.services.analytics import open_alert_counts

            counts = open_alert_counts()
            badges = {
                "iot": counts["iot"],
                "lab": counts["lab"],
                "safety": counts["safety"],
                "alerts_total": counts["total"],
                "rx": Prescription.query.filter(Prescription.status == "Pending").count(),
                "stock": Storage.query.filter(Storage.inventory < LOW_STOCK_THRESHOLD).count(),
                "or": SurgeryRecord.query.filter(SurgeryRecord.status == "InProgress").count(),
            }
        g._badges = badges
        return badges

    @app.context_processor
    def _inject():
        from app.services.backend import backend_label, is_sql_server

        user = g.get("user")
        nav = build_nav(user, _badges()) if user is not None else []
        section, label = page_title_for(nav)
        return {
            "now": datetime.now(),
            "current_user": user,
            "nav_sections": nav,
            "nav_section": section,
            "nav_label": label,
            "badges": _badges() if user is not None else {},
            "role_style": ROLE_STYLE,
            "backend_label": backend_label(),
            "is_demo": not is_sql_server(),
            "hospital_name": app.config.get("HOSPITAL_NAME", "HIS Ops Console"),
        }


def register_errors(app):
    from flask import flash, redirect, url_for
    from flask_wtf.csrf import CSRFError

    @app.errorhandler(CSRFError)
    def csrf_error(_error):
        flash("Your session expired before the form was sent — please try again.", "error")
        return redirect(request.referrer or url_for("auth.login"))

    def render_error(code, title, message):
        template = "errors/error.html"
        return render_template(template, code=code, title=title, message=message), code

    @app.errorhandler(403)
    def forbidden(_error):
        return render_error(403, "No access", "Your role doesn't include this area of the console.")

    @app.errorhandler(404)
    def not_found(_error):
        return render_error(404, "Flatline", "We couldn't find that page — it may have been moved or never existed.")

    @app.errorhandler(500)
    def server_error(_error):
        db.session.rollback()
        return render_error(500, "Something went wrong", "The server hit an unexpected error. The incident was logged.")


def register_cli(app):
    @app.cli.command("demo-reset")
    def demo_reset():
        """Rebuild the SQLite demo database from sample.sql + phase2_sample.sql."""
        from app.demo import build_demo_database

        counts = build_demo_database(app.config["DEMO_SQL_DIR"])
        click.echo(f"Demo database rebuilt ({sum(counts.values())} rows).")

    @app.cli.command("create-account")
    @click.argument("username")
    @click.argument("password")
    @click.argument("role")
    @click.option("--employee", "employee_id", type=int, default=None)
    @click.option("--patient", "patient_id", default=None)
    def create_account(username, password, role, employee_id, patient_id):
        """Create a UserAccount (same rules as sp_Register*Login)."""
        from app.services import ops

        account = ops.create_account(username, password, role, employee_id=employee_id, patient_id=patient_id)
        click.echo(f"Created {account.role} account '{account.username}'.")
