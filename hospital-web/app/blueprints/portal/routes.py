"""
Patient self-service portal - the web counterpart of the vw_My* views
(vw_MyProfile, vw_MyAppointments, vw_MyLabResults, vw_MyPrescriptions,
vw_MyInvoices). Every query is scoped to the signed-in patient, the same
guarantee Row-Level Security gives a patient's own SQL login.
"""
from datetime import date, datetime, timedelta

from flask import abort, flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from sqlalchemy.orm import joinedload, selectinload
from wtforms import DateField, SelectField
from wtforms.validators import DataRequired

from app.blueprints.common import department_choices, doctor_choices, time_slots
from app.blueprints.portal import bp
from app.extensions import db
from app.models import (
    Admission,
    Appointment,
    Invoice,
    LabImagingRequest,
    LabResult,
    Patient,
    PatientAllergy,
    Prescription,
    PrescriptionItem,
)
from app.services import ops


class PortalBookingForm(FlaskForm):
    departmentID = SelectField("Department", coerce=int, validators=[DataRequired()])
    employeeID = SelectField("Doctor", coerce=int, validators=[DataRequired()])
    date = DateField("Date", validators=[DataRequired()])
    time = SelectField("Time", validators=[DataRequired()])
    appointment_type = SelectField("Visit type", choices=[("InPerson", "In person"), ("Online", "Online (video call)")])


def _me():
    if g.user is None or not g.user.patient_id:
        abort(403)
    return db.get_or_404(Patient, g.user.patient_id)


def _my_results(patient):
    return (
        LabResult.query.options(joinedload(LabResult.reference_range), joinedload(LabResult.request))
        .join(LabImagingRequest, LabResult.LabimagingrequestID == LabImagingRequest.id)
        .outerjoin(Appointment, LabImagingRequest.appointmentID == Appointment.id)
        .outerjoin(Admission, LabImagingRequest.admissionID == Admission.id)
        .filter(db.or_(Appointment.patientID == patient.nationalID, Admission.patientID == patient.nationalID))
        .order_by(LabResult.date.desc(), LabResult.id.desc())
        .all()
    )


@bp.route("/")
def index():
    patient = _me()
    today = date.today()
    upcoming = (
        Appointment.query.options(joinedload(Appointment.employee), joinedload(Appointment.department))
        .filter(
            Appointment.patientID == patient.nationalID,
            Appointment.date >= today,
            Appointment.status.in_(["Scheduled", "Rescheduled"]),
        )
        .order_by(Appointment.date, Appointment.time)
        .all()
    )
    invoices = Invoice.query.filter_by(patientID=patient.nationalID).all()
    prescriptions = (
        Prescription.query.options(
            joinedload(Prescription.employee),
            selectinload(Prescription.items).joinedload(PrescriptionItem.drug),
        )
        .filter_by(patientID=patient.nationalID)
        .order_by(Prescription.date.desc())
        .limit(4)
        .all()
    )
    return render_template(
        "portal/index.html",
        patient=patient,
        record=patient.medical_record,
        upcoming=upcoming,
        next_appointment=upcoming[0] if upcoming else None,
        admission=patient.active_admission,
        results=_my_results(patient)[:5],
        prescriptions=prescriptions,
        balance=sum(inv.remaining_balance or 0 for inv in invoices),
        allergies=PatientAllergy.query.filter_by(patientID=patient.nationalID).all(),
    )


@bp.route("/appointments")
def appointments():
    patient = _me()
    rows = (
        Appointment.query.options(joinedload(Appointment.employee), joinedload(Appointment.department))
        .filter_by(patientID=patient.nationalID)
        .order_by(Appointment.date.desc(), Appointment.time.desc())
        .all()
    )
    today = date.today()
    return render_template(
        "portal/appointments.html",
        patient=patient,
        upcoming=[a for a in rows if a.date and a.date >= today and a.is_open][::-1],
        past=[a for a in rows if not (a.date and a.date >= today and a.is_open)],
    )


@bp.route("/appointments/book", methods=["GET", "POST"])
def book():
    patient = _me()
    form = PortalBookingForm()
    form.departmentID.choices = department_choices()
    form.employeeID.choices = doctor_choices()
    form.time.choices = time_slots()
    if request.method == "GET":
        form.date.data = date.today() + timedelta(days=1)
    if form.validate_on_submit():
        try:
            appointment = ops.book_appointment(
                patient_id=patient.nationalID,
                employee_id=form.employeeID.data,
                department_id=form.departmentID.data,
                on_date=form.date.data,
                at_time=datetime.strptime(form.time.data, "%H:%M").time(),
                appointment_type=form.appointment_type.data,
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Your appointment is booked for {appointment.date:%A %d %B} at {form.time.data}.", "success")
            return redirect(url_for("portal.appointments"))
    return render_template("portal/book.html", patient=patient, form=form)


@bp.route("/appointments/<int:appointment_id>/cancel", methods=["POST"])
def cancel(appointment_id):
    patient = _me()
    appointment = db.get_or_404(Appointment, appointment_id)
    if appointment.patientID != patient.nationalID:
        abort(404)
    try:
        ops.cancel_appointment(appointment)
    except ops.OperationError as exc:
        flash(str(exc), "error")
    else:
        flash("Appointment cancelled.", "success")
    return redirect(url_for("portal.appointments"))


@bp.route("/results")
def results():
    patient = _me()
    return render_template("portal/results.html", patient=patient, results=_my_results(patient))


@bp.route("/prescriptions")
def prescriptions():
    patient = _me()
    rows = (
        Prescription.query.options(
            joinedload(Prescription.employee),
            selectinload(Prescription.items).joinedload(PrescriptionItem.drug),
        )
        .filter_by(patientID=patient.nationalID)
        .order_by(Prescription.date.desc(), Prescription.id.desc())
        .all()
    )
    return render_template("portal/prescriptions.html", patient=patient, prescriptions=rows)


@bp.route("/bills")
def bills():
    patient = _me()
    invoices = (
        Invoice.query.filter_by(patientID=patient.nationalID)
        .order_by(Invoice.date.desc(), Invoice.id.desc())
        .all()
    )
    return render_template(
        "portal/bills.html",
        patient=patient,
        invoices=invoices,
        balance=sum(inv.remaining_balance or 0 for inv in invoices),
    )
