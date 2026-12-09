"""Pharmacy: prescriptions, dispensing, the drug list and interaction checks."""
from flask import flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from sqlalchemy.orm import joinedload, selectinload
from wtforms import IntegerField, SelectField, StringField
from wtforms.validators import DataRequired, Length, NumberRange, Optional

from app.blueprints.common import (
    doctor_choices,
    drug_choices,
    encounter_choices,
    flash_form_errors,
    page_arg,
    page_size,
    patient_choices,
    redirect_back,
    split_encounter,
    storage_choices,
)
from app.blueprints.pharmacy import bp
from app.extensions import db
from app.models import (
    Drug,
    DrugInteraction,
    PatientAllergy,
    Prescription,
    PrescriptionItem,
    PrescriptionSafetyAlert,
)
from app.services import ops


class PrescriptionForm(FlaskForm):
    patientID = SelectField("Patient", validators=[DataRequired()])
    encounter = SelectField("Encounter", validators=[DataRequired()], validate_choice=False)
    employeeID = SelectField("Prescribing doctor", coerce=int, validators=[DataRequired()])


class ItemForm(FlaskForm):
    drugID = SelectField("Drug", coerce=int, validators=[DataRequired()])
    dose = StringField("Dose", validators=[Optional(), Length(max=255)])
    duration = StringField("Duration", validators=[Optional(), Length(max=255)])
    quantity = IntegerField("Quantity", validators=[DataRequired(), NumberRange(min=1)])


class DispenseForm(FlaskForm):
    storageID = SelectField("Dispense from", coerce=int, validators=[DataRequired()])


class DrugForm(FlaskForm):
    name = StringField("Name", validators=[DataRequired(), Length(max=255)])
    type = StringField("Class", validators=[Optional(), Length(max=255)])
    description = StringField("Description", validators=[Optional(), Length(max=255)])


class InteractionForm(FlaskForm):
    drugID1 = SelectField("Drug A", coerce=int, validators=[DataRequired()])
    drugID2 = SelectField("Drug B", coerce=int, validators=[DataRequired()])
    severity = SelectField(
        "Severity", choices=[("Minor", "Minor"), ("Moderate", "Moderate"), ("Severe", "Severe")]
    )
    description = StringField("Description", validators=[Optional(), Length(max=255)])


@bp.route("/")
def index():
    status = request.args.get("status", "Pending")
    query = Prescription.query.options(
        joinedload(Prescription.patient),
        joinedload(Prescription.employee),
        selectinload(Prescription.items).options(
            joinedload(PrescriptionItem.drug),
            selectinload(PrescriptionItem.safety_alerts),
        ),
    )
    if status != "all":
        query = query.filter(Prescription.status == status)
    pagination = query.order_by(Prescription.date.desc(), Prescription.id.desc()).paginate(
        page=page_arg(), per_page=page_size(), error_out=False
    )
    counts = dict(
        db.session.query(Prescription.status, db.func.count(Prescription.id))
        .group_by(Prescription.status)
        .all()
    )
    return render_template(
        "pharmacy/index.html",
        pagination=pagination,
        prescriptions=pagination.items,
        status=status,
        counts=counts,
        pending_safety_alert_count=PrescriptionSafetyAlert.query.filter(
            PrescriptionSafetyAlert.acknowledgedAt.is_(None)
        ).count(),
    )


@bp.route("/new", methods=["GET", "POST"])
def create():
    form = PrescriptionForm()
    form.patientID.choices = patient_choices(blank="Select a patient")
    form.employeeID.choices = doctor_choices()
    patient_id = request.values.get("patientID") or request.args.get("patient")
    form.encounter.choices = encounter_choices(patient_id) if patient_id else [("", "Select a patient first")]
    if request.method == "GET":
        if patient_id:
            form.patientID.data = patient_id
        if g.user and g.user.role == "Doctor" and g.user.employee_id:
            form.employeeID.data = g.user.employee_id

    if request.method == "POST" and request.form.get("refresh"):
        return render_template("pharmacy/form.html", form=form)

    if form.validate_on_submit():
        appointment_id, admission_id = split_encounter(form.encounter.data)
        try:
            prescription = ops.issue_prescription(
                form.patientID.data, form.employeeID.data, appointment_id, admission_id
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Prescription #{prescription.id} created. Add the drugs below.", "success")
            return redirect(url_for("pharmacy.detail", prescription_id=prescription.id))
    return render_template("pharmacy/form.html", form=form)


@bp.route("/<int:prescription_id>")
def detail(prescription_id):
    prescription = db.get_or_404(Prescription, prescription_id)
    item_form = ItemForm()
    item_form.drugID.choices = drug_choices()
    dispense_form = DispenseForm()
    dispense_form.storageID.choices = storage_choices()
    allergies = PatientAllergy.query.filter_by(patientID=prescription.patientID).all()
    alerts = (
        PrescriptionSafetyAlert.query.join(PrescriptionItem)
        .filter(PrescriptionItem.prescriptionID == prescription.id)
        .order_by(PrescriptionSafetyAlert.createdAt.desc())
        .all()
    )
    return render_template(
        "pharmacy/detail.html",
        prescription=prescription,
        item_form=item_form,
        dispense_form=dispense_form,
        allergies=allergies,
        safety_alerts=alerts,
    )


@bp.route("/<int:prescription_id>/items", methods=["POST"])
def add_item(prescription_id):
    """sp_AddPrescriptionItem - severe interactions are rejected outright."""
    prescription = db.get_or_404(Prescription, prescription_id)
    form = ItemForm()
    form.drugID.choices = drug_choices()
    if form.validate_on_submit():
        try:
            item, warnings, alerts = ops.add_prescription_item(
                prescription, form.drugID.data, form.dose.data, form.duration.data, form.quantity.data
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            for warning in warnings:
                flash(f"Warning: {warning}", "warning")
            for alert in alerts:
                flash(f"Safety alert ({alert.alertType}, {alert.severity}): {alert.message}", "warning")
            flash(f"{item.drug.name if item.drug else 'Drug'} added.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("pharmacy.detail", prescription_id=prescription_id))


@bp.route("/items/<int:item_id>/remove", methods=["POST"])
def remove_item(item_id):
    item = db.get_or_404(PrescriptionItem, item_id)
    prescription_id = item.prescriptionID
    try:
        ops.remove_prescription_item(item)
    except ops.OperationError as exc:
        flash(str(exc), "error")
    else:
        flash("Item removed.", "success")
    return redirect(url_for("pharmacy.detail", prescription_id=prescription_id))


@bp.route("/<int:prescription_id>/dispense", methods=["POST"])
def dispense(prescription_id):
    """sp_DispenseMedication - writes OUT transactions; inventory drops via trigger."""
    prescription = db.get_or_404(Prescription, prescription_id)
    form = DispenseForm()
    form.storageID.choices = storage_choices()
    if form.validate_on_submit():
        try:
            ops.dispense_prescription(prescription, form.storageID.data)
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Prescription #{prescription.id} dispensed.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("pharmacy.detail", prescription_id=prescription_id))


@bp.route("/<int:prescription_id>/cancel", methods=["POST"])
def cancel(prescription_id):
    prescription = db.get_or_404(Prescription, prescription_id)
    try:
        ops.cancel_prescription(prescription)
    except ops.OperationError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Prescription #{prescription.id} cancelled.", "success")
    return redirect_back("pharmacy.detail", prescription_id=prescription_id)


@bp.route("/drugs", methods=["GET", "POST"])
def drugs():
    term = request.args.get("q", "").strip()
    drug_form = DrugForm(prefix="drug")
    interaction_form = InteractionForm(prefix="ix")
    interaction_form.drugID1.choices = drug_choices()
    interaction_form.drugID2.choices = drug_choices()

    if request.method == "POST" and g.user.role in ("Manager", "Pharmacist"):
        if "drug-name" in request.form and drug_form.validate_on_submit():
            db.session.add(Drug(name=drug_form.name.data, type=drug_form.type.data or None,
                                description=drug_form.description.data or None))
            db.session.commit()
            flash(f"{drug_form.name.data} added.", "success")
            return redirect(url_for("pharmacy.drugs"))
        if "ix-drugID1" in request.form and interaction_form.validate_on_submit():
            a, b = interaction_form.drugID1.data, interaction_form.drugID2.data
            if a == b:
                flash("Pick two different drugs.", "error")
            elif ops.interaction_severity(a, b):
                flash("That pair is already on file.", "error")
            else:
                db.session.add(DrugInteraction(drugID1=a, drugID2=b, severity=interaction_form.severity.data,
                                               description=interaction_form.description.data or None))
                db.session.commit()
                flash("Interaction saved.", "success")
                return redirect(url_for("pharmacy.drugs"))

    query = Drug.query
    if term:
        query = query.filter(db.or_(Drug.name.ilike(f"%{term}%"), Drug.type.ilike(f"%{term}%")))
    return render_template(
        "pharmacy/drugs.html",
        drugs=query.order_by(Drug.name).all(),
        interactions=DrugInteraction.query.options(
            joinedload(DrugInteraction.drug_a), joinedload(DrugInteraction.drug_b)
        ).all(),
        drug_form=drug_form,
        interaction_form=interaction_form,
        term=term,
    )
