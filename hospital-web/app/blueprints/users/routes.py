"""User account administration (Manager only) - UserAccount table."""
from collections import Counter

from flask import flash, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from sqlalchemy.orm import joinedload
from wtforms import PasswordField, SelectField, StringField
from wtforms.validators import DataRequired, Length, Optional

from app.blueprints.common import employee_choices, patient_choices
from app.blueprints.users import bp
from app.extensions import db
from app.models import UserAccount
from app.services import ops


class AccountForm(FlaskForm):
    username = StringField("Username", validators=[DataRequired(), Length(max=100)])
    password = PasswordField("Password", validators=[DataRequired(), Length(min=6, max=100)])
    role = SelectField("Role", choices=[(r, r) for r in ops.ALL_ROLES], validators=[DataRequired()])
    employeeID = SelectField("Employee", coerce=int, validators=[Optional()])
    patientID = SelectField("Patient", validators=[Optional()])


@bp.route("/")
def index():
    role = request.args.get("role", "")
    term = request.args.get("q", "").strip()
    query = UserAccount.query.options(joinedload(UserAccount.employee), joinedload(UserAccount.patient))
    if role:
        query = query.filter(UserAccount.role == role)
    if term:
        query = query.filter(UserAccount.username.ilike(f"%{term}%"))
    accounts = query.order_by(UserAccount.role, UserAccount.username).all()
    role_counts = Counter(r for (r,) in db.session.query(UserAccount.role).all())
    return render_template(
        "users/index.html",
        accounts=accounts,
        role=role,
        term=term,
        role_counts=role_counts,
        roles=ops.ALL_ROLES,
    )


@bp.route("/new", methods=["GET", "POST"])
def create():
    form = AccountForm()
    form.employeeID.choices = employee_choices(blank="Select an employee")
    form.patientID.choices = patient_choices(blank="Select a patient")
    if form.validate_on_submit():
        try:
            account = ops.create_account(
                form.username.data,
                form.password.data,
                form.role.data,
                employee_id=form.employeeID.data or None,
                patient_id=form.patientID.data or None,
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Account '{account.username}' created ({account.role}).", "success")
            return redirect(url_for("users.index"))
    return render_template("users/form.html", form=form)


@bp.route("/<int:account_id>/toggle", methods=["POST"])
def toggle(account_id):
    account = db.get_or_404(UserAccount, account_id)
    ops.toggle_account(account)
    flash(f"Account '{account.username}' {'activated' if account.isActive else 'deactivated'}.", "success")
    return redirect(url_for("users.index", role=request.args.get("role", "")))


@bp.route("/<int:account_id>/reset", methods=["POST"])
def reset(account_id):
    account = db.get_or_404(UserAccount, account_id)
    try:
        ops.set_password(account, request.form.get("password", ""))
    except ops.OperationError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Password reset for '{account.username}'.", "success")
    return redirect(url_for("users.index"))
