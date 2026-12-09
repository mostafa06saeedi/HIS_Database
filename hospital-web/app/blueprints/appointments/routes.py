"""Appointments: booking, rescheduling and the check-in / visit / check-out flow."""
from datetime import date, datetime, timedelta

from flask import flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from sqlalchemy.orm import joinedload
from wtforms import DateField, SelectField
from wtforms.validators import DataRequired

from app.blueprints.appointments import bp
from app.blueprints.common import (
    department_choices,
    doctor_choices,
    page_arg,
    page_size,
    patient_choices,
    redirect_back,
    time_slots,
)
from app.extensions import db
from app.models import Appointment, Department, Doctor, Employee, Patient
from app.services import ops


class BookingForm(FlaskForm):
    patientID = SelectField("Patient", validators=[DataRequired()])
    departmentID = SelectField("Department", coerce=int, validators=[DataRequired()])
    employeeID = SelectField("Physician", coerce=int, validators=[DataRequired()])
    date = DateField("Date", validators=[DataRequired()])
    time = SelectField("Time", validators=[DataRequired()])
    appointment_type = SelectField(
        "Visit type", choices=[("InPerson", "In person"), ("Online", "Online")], validators=[DataRequired()]
    )


class RescheduleForm(FlaskForm):
    date = DateField("New date", validators=[DataRequired()])
    time = SelectField("New time", validators=[DataRequired()])


SCOPES = {
    "today": "Today",
    "upcoming": "Upcoming",
    "past": "Past",
    "all": "All",
}


@bp.route("/")
def index():
    scope = request.args.get("scope", "today")
    status = request.args.get("status", "")
    doctor_id = request.args.get("doctor", type=int)
    department_id = request.args.get("department", type=int)
    term = request.args.get("q", "").strip()
    today = date.today()

    query = Appointment.query.options(
        joinedload(Appointment.patient),
        joinedload(Appointment.employee),
        joinedload(Appointment.department),
    )
    if scope == "today":
        query = query.filter(Appointment.date == today)
    elif scope == "upcoming":
        query = query.filter(Appointment.date >= today)
    elif scope == "past":
        query = query.filter(Appointment.date < today)
    if status:
        query = query.filter(Appointment.status == status)
    if doctor_id:
        query = query.filter(Appointment.employeeID == doctor_id)
    if department_id:
        query = query.filter(Appointment.departmentID == department_id)
    if term:
        query = query.join(Patient, Appointment.patientID == Patient.nationalID).filter(
            db.or_(Patient.name.ilike(f"%{term}%"), Patient.nationalID.ilike(f"%{term}%"))
        )

    if scope in ("today", "upcoming"):
        query = query.order_by(Appointment.date, Appointment.time)
    else:
        query = query.order_by(Appointment.date.desc(), Appointment.time.desc())
    pagination = query.paginate(page=page_arg(), per_page=page_size(), error_out=False)

    todays = Appointment.query.filter(Appointment.date == today).all()
    flow = {
        "booked": sum(1 for a in todays if a.stage == "booked"),
        "waiting": sum(1 for a in todays if a.stage == "waiting"),
        "in-visit": sum(1 for a in todays if a.stage == "in-visit"),
        "done": sum(1 for a in todays if a.stage == "done"),
        "cancelled": sum(1 for a in todays if a.stage == "cancelled"),
    }
    waits = [a.wait_minutes for a in todays if a.wait_minutes is not None]
    return render_template(
        "appointments/list.html",
        pagination=pagination,
        appointments=pagination.items,
        scope=scope,
        scopes=SCOPES,
        status=status,
        doctor_id=doctor_id,
        department_id=department_id,
        term=term,
        flow=flow,
        avg_wait=round(sum(waits) / len(waits)) if waits else None,
        doctors=Employee.query.join(Doctor, Doctor.employeeID == Employee.id).order_by(Employee.name).all(),
        departments=Department.query.order_by(Department.name).all(),
    )


@bp.route("/new", methods=["GET", "POST"])
def create():
    form = BookingForm()
    form.patientID.choices = patient_choices(blank="Select a patient")
    form.departmentID.choices = department_choices()
    form.employeeID.choices = doctor_choices()
    form.time.choices = time_slots()
    if request.method == "GET":
        form.date.data = date.today() + timedelta(days=1)
        if request.args.get("patient"):
            form.patientID.data = request.args["patient"]
        if g.user and g.user.employee_id and g.user.role == "Doctor":
            form.employeeID.data = g.user.employee_id

    if form.validate_on_submit():
        try:
            appointment = ops.book_appointment(
                patient_id=form.patientID.data,
                employee_id=form.employeeID.data,
                department_id=form.departmentID.data,
                on_date=form.date.data,
                at_time=datetime.strptime(form.time.data, "%H:%M").time(),
                appointment_type=form.appointment_type.data,
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Appointment #{appointment.id} booked for {appointment.date} at {form.time.data}.", "success")
            return redirect(url_for("appointments.index", scope="upcoming"))
    return render_template("appointments/form.html", form=form)


@bp.route("/<int:appointment_id>/reschedule", methods=["GET", "POST"])
def reschedule(appointment_id):
    appointment = db.get_or_404(Appointment, appointment_id)
    form = RescheduleForm()
    form.time.choices = time_slots()
    if request.method == "GET":
        form.date.data = max(appointment.date or date.today(), date.today())
        if appointment.time:
            form.time.data = appointment.time.strftime("%H:%M")
    if form.validate_on_submit():
        try:
            ops.reschedule_appointment(
                appointment, form.date.data, datetime.strptime(form.time.data, "%H:%M").time()
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Appointment #{appointment.id} moved to {appointment.date} {form.time.data}.", "success")
            return redirect(url_for("appointments.index", scope="upcoming"))
    return render_template("appointments/reschedule.html", form=form, appointment=appointment)


def _action(appointment_id, operation, message):
    appointment = db.get_or_404(Appointment, appointment_id)
    try:
        operation(appointment)
    except ops.OperationError as exc:
        flash(str(exc), "error")
    else:
        flash(message.format(id=appointment.id), "success")
    return redirect_back("appointments.index")


@bp.route("/<int:appointment_id>/check-in", methods=["POST"])
def check_in(appointment_id):
    """Phase 2 §3 - sp_CheckInAppointment: starts the wait-time clock."""
    return _action(appointment_id, ops.check_in, "Appointment #{id} checked in.")


@bp.route("/<int:appointment_id>/start-service", methods=["POST"])
def start_service(appointment_id):
    """Phase 2 §3 - sp_StartAppointmentService: closes the wait-time clock."""
    return _action(appointment_id, ops.start_visit, "Visit started for appointment #{id}.")


@bp.route("/<int:appointment_id>/check-out", methods=["POST"])
def check_out(appointment_id):
    """Phase 2 §3 - sp_CheckOutAppointment: ends the visit, completes it."""
    return _action(appointment_id, ops.complete_visit, "Appointment #{id} completed.")


@bp.route("/<int:appointment_id>/cancel", methods=["POST"])
def cancel(appointment_id):
    """sp_CancelAppointment."""
    return _action(appointment_id, ops.cancel_appointment, "Appointment #{id} cancelled.")
