"""Billing: invoices, invoice items and payments."""
from flask import flash, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from sqlalchemy.orm import joinedload
from wtforms import FloatField, SelectField, StringField
from wtforms.validators import DataRequired, Length, NumberRange, Optional

from app.blueprints.common import (
    encounter_choices,
    flash_form_errors,
    page_arg,
    page_size,
    patient_choices,
    payment_method_choices,
    split_encounter,
)
from app.blueprints.financial import bp
from app.extensions import db
from app.models import Invoice, InvoiceItem, Patient, Payment
from app.services import ops


class InvoiceForm(FlaskForm):
    patientID = SelectField("Patient", validators=[DataRequired()])
    encounter = SelectField("Visit", validators=[DataRequired()], validate_choice=False)
    paymentmethodID = SelectField("Preferred payment method", coerce=int, validators=[Optional()])


class ItemForm(FlaskForm):
    item = StringField("Item", validators=[DataRequired(), Length(max=255)])
    type = SelectField("Type", choices=[
        ("Service", "Service"), ("Room", "Room"), ("Medication", "Medication"),
        ("Lab", "Lab"), ("Imaging", "Imaging"), ("Procedure", "Procedure"), ("Other", "Other"),
    ])
    description = StringField("Description", validators=[Optional(), Length(max=255)])
    amount = FloatField("Amount", validators=[DataRequired(), NumberRange(min=0.01)])


class PaymentForm(FlaskForm):
    amount = FloatField("Amount", validators=[DataRequired(), NumberRange(min=0.01)])
    paymentmethodID = SelectField("Method", coerce=int, validators=[Optional()])
    type = SelectField("Type", choices=[("Payment", "Payment"), ("Prepayment", "Prepayment")])


@bp.route("/")
def index():
    status = request.args.get("status", "")
    term = request.args.get("q", "").strip()
    query = Invoice.query.options(joinedload(Invoice.patient), joinedload(Invoice.insurance))
    if status:
        query = query.filter(Invoice.status == status)
    if term:
        query = query.join(Patient, Invoice.patientID == Patient.nationalID).filter(
            db.or_(Patient.name.ilike(f"%{term}%"), Patient.nationalID.ilike(f"%{term}%"))
        )
    pagination = query.order_by(Invoice.date.desc(), Invoice.id.desc()).paginate(
        page=page_arg(), per_page=page_size(), error_out=False
    )
    billed = db.session.query(db.func.coalesce(db.func.sum(Invoice.total_amount), 0)).scalar() or 0
    insured = db.session.query(db.func.coalesce(db.func.sum(Invoice.insuranceAmount), 0)).scalar() or 0
    collected = db.session.query(db.func.coalesce(db.func.sum(Payment.amount), 0)).scalar() or 0
    outstanding = sum(
        max((patient_amount or 0) - (paid or 0), 0)
        for patient_amount, paid in db.session.query(Invoice.patientAmount, Invoice.paidAmount).filter(
            Invoice.status != "Paid"
        )
    )
    counts = dict(db.session.query(Invoice.status, db.func.count(Invoice.id)).group_by(Invoice.status).all())
    return render_template(
        "financial/index.html",
        pagination=pagination,
        invoices=pagination.items,
        status=status,
        term=term,
        totals={"billed": billed, "insured": insured, "collected": collected, "outstanding": outstanding},
        counts=counts,
    )


@bp.route("/new", methods=["GET", "POST"])
def create():
    form = InvoiceForm()
    form.patientID.choices = patient_choices(blank="Select a patient")
    form.paymentmethodID.choices = payment_method_choices(blank="-")
    patient_id = request.values.get("patientID") or request.args.get("patient")
    form.encounter.choices = encounter_choices(patient_id) if patient_id else [("", "Select a patient first")]
    if request.method == "GET" and patient_id:
        form.patientID.data = patient_id
    if request.method == "POST" and request.form.get("refresh"):
        return render_template("financial/form.html", form=form)
    if form.validate_on_submit():
        appointment_id, admission_id = split_encounter(form.encounter.data)
        try:
            invoice = ops.create_invoice(
                form.patientID.data, admission_id, appointment_id, form.paymentmethodID.data or None
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Invoice #{invoice.id} created. Add the line items below.", "success")
            return redirect(url_for("financial.detail", invoice_id=invoice.id))
    return render_template("financial/form.html", form=form)


@bp.route("/<int:invoice_id>")
def detail(invoice_id):
    invoice = db.get_or_404(Invoice, invoice_id)
    item_form = ItemForm(prefix="item")
    payment_form = PaymentForm(prefix="pay")
    payment_form.paymentmethodID.choices = payment_method_choices(blank="-")
    if invoice.remaining_balance:
        payment_form.amount.data = round(invoice.remaining_balance, 2)
    return render_template(
        "financial/detail.html", invoice=invoice, item_form=item_form, payment_form=payment_form
    )


@bp.route("/<int:invoice_id>/print")
def print_view(invoice_id):
    invoice = db.get_or_404(Invoice, invoice_id)
    return render_template("financial/print.html", invoice=invoice)


@bp.route("/<int:invoice_id>/items", methods=["POST"])
def add_item(invoice_id):
    """sp_AddInvoiceItem - totals recalculated by trg_invoiceitem_recalculate_total."""
    invoice = db.get_or_404(Invoice, invoice_id)
    form = ItemForm(prefix="item")
    if form.validate_on_submit():
        try:
            ops.add_invoice_item(invoice, form.item.data, form.type.data, form.description.data, form.amount.data)
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash("Item added.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("financial.detail", invoice_id=invoice_id))


@bp.route("/items/<int:item_id>/remove", methods=["POST"])
def remove_item(item_id):
    line = db.get_or_404(InvoiceItem, item_id)
    invoice_id = line.invoiceID
    ops.remove_invoice_item(line)
    flash("Item removed.", "success")
    return redirect(url_for("financial.detail", invoice_id=invoice_id))


@bp.route("/<int:invoice_id>/payments", methods=["POST"])
def record_payment(invoice_id):
    """sp_RecordPayment - paidAmount/status updated by trg_payment_update_invoice."""
    invoice = db.get_or_404(Invoice, invoice_id)
    form = PaymentForm(prefix="pay")
    form.paymentmethodID.choices = payment_method_choices(blank="-")
    if form.validate_on_submit():
        try:
            ops.record_payment(invoice, form.amount.data, form.paymentmethodID.data or None, form.type.data)
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Payment of {form.amount.data:,.2f} recorded.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("financial.detail", invoice_id=invoice_id))
