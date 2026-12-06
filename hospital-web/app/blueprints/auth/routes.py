"""Sign-in / sign-out / change password (sp_Login, sp_Logout, sp_ChangePassword)."""
from urllib.parse import urlparse

from flask import flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from wtforms import PasswordField, StringField
from wtforms.validators import DataRequired, EqualTo, Length

from app.auth import home_endpoint, login_user, logout_user
from app.blueprints.auth import bp
from app.extensions import db
from app.models import UserAccount
from app.services import ops
from app.services.backend import is_sql_server

DEMO_ROLE_ORDER = ["Manager", "Doctor", "Nurse", "Pharmacist", "LabTech", "Reception", "Patient"]


class LoginForm(FlaskForm):
    username = StringField("Username", validators=[DataRequired(), Length(max=100)])
    password = PasswordField("Password", validators=[DataRequired(), Length(max=100)])


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField("Current password", validators=[DataRequired()])
    new_password = PasswordField("New password", validators=[DataRequired(), Length(min=6, max=100)])
    confirm = PasswordField(
        "Confirm new password", validators=[DataRequired(), EqualTo("new_password", "Passwords don't match.")]
    )


def _safe_next(target):
    if not target:
        return None
    parsed = urlparse(target)
    if parsed.netloc or not target.startswith("/") or target.startswith("//"):
        return None
    return target


def _demo_accounts():
    """One sample account per role, shown as quick-fill chips in demo mode."""
    if is_sql_server():
        return []
    accounts = []
    for role in DEMO_ROLE_ORDER:
        account = (
            UserAccount.query.filter_by(role=role, isActive=True)
            .order_by(UserAccount.id)
            .first()
        )
        if account:
            name = account.employee.name if account.employee else (account.patient.name if account.patient else account.username)
            accounts.append({"role": role, "username": account.username, "name": name})
    return accounts


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.get("user") is not None:
        return redirect(url_for(home_endpoint(g.user)))
    form = LoginForm()
    error = None
    if form.validate_on_submit():
        account, error = ops.authenticate(form.username.data, form.password.data)
        if account is not None:
            login_user(account)
            name = account.employee.name if account.employee else (account.patient.name if account.patient else account.username)
            flash(f"Welcome back, {name}.", "success")
            target = _safe_next(request.args.get("next"))
            if account.role == "Patient" and (not target or not target.startswith("/portal")):
                target = None
            return redirect(target or url_for("portal.index" if account.role == "Patient" else "dashboard.index"))
    return render_template(
        "auth/login.html",
        form=form,
        error=error,
        demo_accounts=_demo_accounts(),
        demo_password="Passw0rd!",
    )


@bp.route("/logout", methods=["GET", "POST"])
def logout():
    logout_user()
    flash("You have been signed out.", "success")
    return redirect(url_for("auth.login"))


@bp.route("/profile", methods=["GET", "POST"])
def profile():
    account = db.session.get(UserAccount, g.user.id) if g.user and not g.user.is_dev else None
    form = ChangePasswordForm()
    if account is not None and form.validate_on_submit():
        try:
            ops.change_password(account, form.current_password.data, form.new_password.data)
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash("Password changed.", "success")
            return redirect(url_for("auth.profile"))
    return render_template("auth/profile.html", account=account, form=form)
