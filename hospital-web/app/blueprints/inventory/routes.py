"""Inventory: storage levels and stock movements."""
from flask import flash, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from sqlalchemy.orm import joinedload
from wtforms import IntegerField, SelectField, StringField
from wtforms.validators import DataRequired, Length, NumberRange, Optional

from app.blueprints.common import drug_choices, flash_form_errors, page_arg, storage_choices
from app.blueprints.inventory import bp
from app.extensions import db
from app.models import Storage, StorageTransaction
from app.models.inventory import LOW_STOCK_THRESHOLD
from app.services import ops


class MovementForm(FlaskForm):
    storageID = SelectField("Storage", coerce=int, validators=[DataRequired()])
    drugID = SelectField("Drug", coerce=int, validators=[DataRequired()])
    type = SelectField("Type", choices=[("IN", "Receive"), ("OUT", "Issue")])
    quantity = IntegerField("Quantity", validators=[DataRequired(), NumberRange(min=1)])
    reason = StringField("Reason", validators=[Optional(), Length(max=255)])


class StorageForm(FlaskForm):
    name = StringField("Name", validators=[DataRequired(), Length(max=255)])
    type = SelectField("Type", choices=[("Pharmacy", "Pharmacy"), ("Ward", "Ward"), ("Equipment", "Equipment")])
    inventory = IntegerField("Opening count", validators=[Optional(), NumberRange(min=0)], default=0)


def _forms():
    movement = MovementForm(prefix="mv")
    movement.storageID.choices = storage_choices()
    movement.drugID.choices = drug_choices()
    storage = StorageForm(prefix="st")
    return movement, storage


@bp.route("/")
def index():
    movement_form, storage_form = _forms()
    storage_id = request.args.get("storage", type=int)
    kind = request.args.get("type", "")
    query = StorageTransaction.query.options(
        joinedload(StorageTransaction.storage), joinedload(StorageTransaction.drug)
    )
    if storage_id:
        query = query.filter(StorageTransaction.storageID == storage_id)
    if kind:
        query = query.filter(StorageTransaction.type == kind)
    pagination = query.order_by(StorageTransaction.date.desc(), StorageTransaction.id.desc()).paginate(
        page=page_arg(), per_page=20, error_out=False
    )
    locations = Storage.query.order_by(Storage.name).all()
    peak = max([s.inventory or 0 for s in locations] + [1])
    totals = dict(
        db.session.query(StorageTransaction.type, db.func.sum(StorageTransaction.quantity))
        .group_by(StorageTransaction.type)
        .all()
    )
    return render_template(
        "inventory/index.html",
        locations=locations,
        peak=peak,
        low_threshold=LOW_STOCK_THRESHOLD,
        pagination=pagination,
        transactions=pagination.items,
        storage_id=storage_id,
        kind=kind,
        totals=totals,
        movement_form=movement_form,
        storage_form=storage_form,
    )


@bp.route("/movement", methods=["POST"])
def movement():
    """sp_ReceiveStock (IN) / manual issue (OUT)."""
    form, _ = _forms()
    if form.validate_on_submit():
        try:
            ops.record_stock_movement(
                form.storageID.data, form.drugID.data, form.quantity.data, form.type.data, form.reason.data
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Saved: {form.quantity.data} units {'in' if form.type.data == 'IN' else 'out'}.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("inventory.index"))


@bp.route("/storage", methods=["POST"])
def add_storage():
    """sp_AddInventoryItem."""
    _, form = _forms()
    if form.validate_on_submit():
        ops.add_storage(form.name.data, form.type.data, form.inventory.data or 0)
        flash(f"Storage location '{form.name.data}' added.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("inventory.index"))
