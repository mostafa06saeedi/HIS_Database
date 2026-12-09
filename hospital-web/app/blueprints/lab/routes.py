"""Lab and imaging: requests, results and alerts for out-of-range values."""
from flask import flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from sqlalchemy.orm import joinedload, selectinload
from wtforms import SelectField, StringField
from wtforms.validators import DataRequired, Length, Optional

from app.blueprints.common import (
    doctor_choices,
    employee_choices,
    encounter_choices,
    flash_form_errors,
    page_arg,
    page_size,
    patient_choices,
    redirect_back,
    reference_choices,
    split_encounter,
)
from app.blueprints.lab import bp
from app.extensions import db
from app.models import Admission, Appointment, Doctor, LabAlert, LabImagingRequest, LabResult
from app.services import ops


class LabRequestForm(FlaskForm):
    patientID = SelectField("Patient", validators=[DataRequired()])
    encounter = SelectField("Encounter", validators=[DataRequired()], validate_choice=False)
    employeeID = SelectField("Requesting doctor", coerce=int, validators=[DataRequired()])
    type = SelectField("Type", choices=[("Lab", "Lab test"), ("Imaging", "Imaging")], validators=[DataRequired()])


class LabResultForm(FlaskForm):
    reference = SelectField("Test / reference range", coerce=int, validators=[Optional()])
    value = StringField("Result value", validators=[DataRequired(), Length(max=255)])
    reportedBy = SelectField("Reported by", coerce=int, validators=[Optional()])
    description = StringField("Notes", validators=[Optional(), Length(max=255)])


@bp.route("/")
def index():
    status = request.args.get("status", "")
    kind = request.args.get("type", "")
    query = LabImagingRequest.query.options(
        joinedload(LabImagingRequest.employee),
        joinedload(LabImagingRequest.appointment).joinedload(Appointment.patient),
        joinedload(LabImagingRequest.admission).joinedload(Admission.patient),
        selectinload(LabImagingRequest.results).joinedload(LabResult.reference_range),
    )
    if status:
        query = query.filter(LabImagingRequest.status == status)
    if kind:
        query = query.filter(LabImagingRequest.type == kind)
    pagination = query.order_by(LabImagingRequest.date.desc(), LabImagingRequest.id.desc()).paginate(
        page=page_arg(), per_page=page_size(), error_out=False
    )
    counts = dict(
        db.session.query(LabImagingRequest.status, db.func.count(LabImagingRequest.id))
        .group_by(LabImagingRequest.status)
        .all()
    )
    return render_template(
        "lab/index.html",
        pagination=pagination,
        requests=pagination.items,
        status=status,
        kind=kind,
        counts=counts,
        open_alert_count=LabAlert.query.filter(LabAlert.status != "Resolved").count(),
    )


@bp.route("/new", methods=["GET", "POST"])
def create():
    form = LabRequestForm()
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
        return render_template("lab/form.html", form=form)

    if form.validate_on_submit():
        appointment_id, admission_id = split_encounter(form.encounter.data)
        try:
            lab_request = ops.request_lab(form.employeeID.data, form.type.data, appointment_id, admission_id)
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"{lab_request.type} request #{lab_request.id} sent to the lab.", "success")
            return redirect(url_for("lab.detail", request_id=lab_request.id))
    return render_template("lab/form.html", form=form)


@bp.route("/requests/<int:request_id>")
def detail(request_id):
    lab_request = db.get_or_404(LabImagingRequest, request_id)
    form = LabResultForm()
    form.reference.choices = reference_choices(blank="Not in the list / qualitative")
    form.reportedBy.choices = employee_choices(blank="Select")
    if g.user and g.user.employee_id:
        form.reportedBy.data = g.user.employee_id
    return render_template("lab/detail.html", lab_request=lab_request, form=form)


@bp.route("/requests/<int:request_id>/start", methods=["POST"])
def start(request_id):
    lab_request = db.get_or_404(LabImagingRequest, request_id)
    try:
        ops.start_lab_processing(lab_request)
    except ops.OperationError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Request #{lab_request.id} is now in progress.", "success")
    return redirect_back("lab.detail", request_id=request_id)


@bp.route("/requests/<int:request_id>/result", methods=["POST"])
def record_result(request_id):
    """sp_RecordLabResult - trg_labresult_critical_alert raises the alert."""
    lab_request = db.get_or_404(LabImagingRequest, request_id)
    form = LabResultForm()
    form.reference.choices = reference_choices(blank="-")
    form.reportedBy.choices = employee_choices(blank="-")
    if form.validate_on_submit():
        try:
            result, alert = ops.record_lab_result(
                lab_request,
                form.reportedBy.data or None,
                form.reference.data or None,
                form.value.data.strip(),
                form.description.data,
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            if alert is not None:
                doctor = alert.doctor.employee.name if alert.doctor and alert.doctor.employee else "the care team"
                flash(f"Result is out of range. Lab alert #{alert.id} was sent to {doctor}.", "warning")
            else:
                flash("Result saved. It is within the reference range.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("lab.detail", request_id=request_id))


@bp.route("/alerts")
def alerts():
    status_filter = request.args.get("status", "open")
    query = LabAlert.query.options(
        joinedload(LabAlert.doctor).joinedload(Doctor.employee),
        joinedload(LabAlert.lab_result).options(
            joinedload(LabResult.reference_range),
            joinedload(LabResult.request).options(
                joinedload(LabImagingRequest.appointment).joinedload(Appointment.patient),
                joinedload(LabImagingRequest.admission).joinedload(Admission.patient),
            ),
        ),
    )
    if status_filter == "open":
        query = query.filter(LabAlert.status != "Resolved")
    alert_rows = query.order_by(LabAlert.createdAt.desc(), LabAlert.id.desc()).all()
    return render_template("lab/alerts.html", alerts=alert_rows, status_filter=status_filter)


@bp.route("/alerts/<int:alert_id>/acknowledge", methods=["POST"])
def acknowledge_alert(alert_id):
    alert = db.get_or_404(LabAlert, alert_id)
    try:
        ops.acknowledge_lab_alert(alert)
    except ops.OperationError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Lab alert #{alert.id} confirmed.", "success")
    return redirect_back("lab.alerts")


@bp.route("/alerts/<int:alert_id>/resolve", methods=["POST"])
def resolve_alert(alert_id):
    alert = db.get_or_404(LabAlert, alert_id)
    ops.resolve_lab_alert(alert)
    flash(f"Lab alert #{alert.id} marked resolved.", "success")
    return redirect_back("lab.alerts")
