"""Staff list, staff pages and the weekly shift roster."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from flask import flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from sqlalchemy.orm import joinedload, selectinload
from wtforms import DateField, SelectField, TimeField
from wtforms.validators import DataRequired

from app.auth import roles_required
from app.blueprints.common import employee_choices, flash_form_errors
from app.blueprints.staff import bp
from app.extensions import db
from app.models import (
    Admission,
    AdminStaff,
    Appointment,
    Department,
    Doctor,
    Employee,
    EmployeeShift,
    Nurse,
    Shift,
    Surgeon,
    SurgeryRecord,
)
from app.services import ops

SUBTYPES = {
    "doctor": ("Doctors", Doctor),
    "surgeon": ("Surgeons", Surgeon),
    "nurse": ("Nurses", Nurse),
    "admin": ("Admin staff", AdminStaff),
}


class ShiftForm(FlaskForm):
    shiftDate = DateField("Date", validators=[DataRequired()])
    shiftType = SelectField("Shift", choices=[("Morning", "Morning"), ("Evening", "Evening"), ("Night", "Night")])
    startTime = TimeField("Starts", validators=[DataRequired()])
    endTime = TimeField("Ends", validators=[DataRequired()])


class AssignForm(FlaskForm):
    employeeID = SelectField("Employee", coerce=int, validators=[DataRequired()])
    shiftID = SelectField("Shift", coerce=int, validators=[DataRequired()])


@bp.route("/")
def index():
    subtype = request.args.get("type", "")
    department_id = request.args.get("department", type=int)
    term = request.args.get("q", "").strip()
    query = Employee.query.options(
        joinedload(Employee.department),
        selectinload(Employee.doctor_profile),
        selectinload(Employee.surgeon_profile),
        selectinload(Employee.nurse_profile),
        selectinload(Employee.adminstaff_profile),
    )
    if subtype in SUBTYPES:
        model = SUBTYPES[subtype][1]
        query = query.join(model, model.employeeID == Employee.id)
    if department_id:
        query = query.filter(Employee.departmentID == department_id)
    if term:
        query = query.filter(db.or_(Employee.name.ilike(f"%{term}%"), Employee.specialization.ilike(f"%{term}%")))
    employees = query.order_by(Employee.name).all()
    counts = {key: db.session.query(model.employeeID).count() for key, (_, model) in SUBTYPES.items()}
    counts["all"] = Employee.query.count()
    today_shift_ids = [s.id for s in Shift.query.filter(Shift.shiftDate == date.today())]
    on_duty = {
        es.employeeID for es in EmployeeShift.query.filter(EmployeeShift.shiftID.in_(today_shift_ids or [-1]))
    }
    return render_template(
        "staff/index.html",
        employees=employees,
        subtype=subtype,
        subtypes=SUBTYPES,
        department_id=department_id,
        term=term,
        counts=counts,
        on_duty=on_duty,
        departments=Department.query.order_by(Department.name).all(),
    )


@bp.route("/<int:employee_id>")
def detail(employee_id):
    employee = db.get_or_404(Employee, employee_id)
    today = date.today()
    shifts = (
        Shift.query.join(EmployeeShift, EmployeeShift.shiftID == Shift.id)
        .filter(EmployeeShift.employeeID == employee.id)
        .order_by(Shift.shiftDate.desc())
        .limit(14)
        .all()
    )
    upcoming = (
        Appointment.query.filter(Appointment.employeeID == employee.id, Appointment.date >= today)
        .order_by(Appointment.date, Appointment.time)
        .limit(8)
        .all()
    )
    inpatients = Admission.query.filter(
        Admission.employeeID == employee.id, Admission.exitdate.is_(None)
    ).all()
    surgeries = []
    if employee.surgeon_profile:
        surgeries = (
            SurgeryRecord.query.filter(SurgeryRecord.surgeonID == employee.id)
            .order_by(SurgeryRecord.scheduledStart.desc())
            .limit(8)
            .all()
        )
    stats = {
        "appointments": Appointment.query.filter(Appointment.employeeID == employee.id).count(),
        "completed": Appointment.query.filter(
            Appointment.employeeID == employee.id, Appointment.status == "Completed"
        ).count(),
        "admissions": Admission.query.filter(Admission.employeeID == employee.id).count(),
        "shifts": EmployeeShift.query.filter(EmployeeShift.employeeID == employee.id).count(),
    }
    return render_template(
        "staff/detail.html",
        employee=employee,
        shifts=shifts,
        upcoming=upcoming,
        inpatients=inpatients,
        surgeries=surgeries,
        stats=stats,
    )


def _week_start(value):
    return value - timedelta(days=value.weekday())


@bp.route("/shifts")
def shifts():
    fallback = False
    try:
        anchor = datetime.strptime(request.args.get("week", ""), "%Y-%m-%d").date()
    except ValueError:
        anchor = date.today()
        this_week = _week_start(anchor)
        has_shifts = Shift.query.filter(
            Shift.shiftDate >= this_week, Shift.shiftDate <= this_week + timedelta(days=6)
        ).first()
        latest = db.session.query(db.func.max(Shift.shiftDate)).scalar()
        if has_shifts is None and latest is not None:
            anchor, fallback = latest, True
    start = _week_start(anchor)
    days = [start + timedelta(days=i) for i in range(7)]
    week_shifts = (
        Shift.query.filter(Shift.shiftDate >= days[0], Shift.shiftDate <= days[-1])
        .order_by(Shift.shiftDate, Shift.startTime)
        .all()
    )
    roster = defaultdict(list)
    for shift in week_shifts:
        roster[shift.shiftDate].append(shift)
    staff_by_shift = defaultdict(list)
    week_assignments = EmployeeShift.query.options(joinedload(EmployeeShift.employee)).filter(
        EmployeeShift.shiftID.in_([s.id for s in week_shifts] or [-1])
    )
    for assignment in week_assignments:
        staff_by_shift[assignment.shiftID].append(assignment)

    shift_form = ShiftForm(prefix="shift")
    shift_form.shiftDate.data = anchor
    assign_form = AssignForm(prefix="assign")
    assign_form.employeeID.choices = employee_choices()
    assign_form.shiftID.choices = [
        (s.id, f"{s.shiftDate:%a %d %b}, {s.shiftType} {s.startTime:%H:%M}-{s.endTime:%H:%M}")
        for s in week_shifts if s.startTime and s.endTime and s.shiftDate
    ]
    type_counts = Counter(s.shiftType for s in week_shifts)
    return render_template(
        "staff/shifts.html",
        days=days,
        roster=roster,
        staff_by_shift=staff_by_shift,
        prev_week=(start - timedelta(days=7)).isoformat(),
        next_week=(start + timedelta(days=7)).isoformat(),
        this_week=_week_start(date.today()).isoformat(),
        week_start=start,
        shift_form=shift_form,
        assign_form=assign_form,
        type_counts=type_counts,
        fallback=fallback,
        can_manage=g.user.role == "Manager",
    )


@bp.route("/shifts/new", methods=["POST"])
@roles_required("Manager")
def create_shift():
    form = ShiftForm(prefix="shift")
    if form.validate_on_submit():
        shift = ops.create_shift(form.shiftDate.data, form.startTime.data, form.endTime.data, form.shiftType.data)
        flash(f"{shift.shiftType} shift added for {shift.shiftDate:%a %d %b}.", "success")
        return redirect(url_for("staff.shifts", week=shift.shiftDate.isoformat()))
    flash_form_errors(form)
    return redirect(url_for("staff.shifts"))


@bp.route("/shifts/assign", methods=["POST"])
@roles_required("Manager")
def assign_shift():
    form = AssignForm(prefix="assign")
    form.employeeID.choices = employee_choices()
    form.shiftID.choices = [(s.id, str(s.id)) for s in Shift.query.all()]
    week = request.form.get("week", "")
    if form.validate_on_submit():
        try:
            ops.assign_shift(form.employeeID.data, form.shiftID.data)
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash("Employee added to the shift.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("staff.shifts", week=week) if week else url_for("staff.shifts"))


@bp.route("/shifts/assignments/<int:assignment_id>/remove", methods=["POST"])
@roles_required("Manager")
def remove_assignment(assignment_id):
    assignment = db.get_or_404(EmployeeShift, assignment_id)
    week = assignment.shift.shiftDate.isoformat() if assignment.shift and assignment.shift.shiftDate else ""
    ops.remove_shift_assignment(assignment)
    flash("Removed from shift.", "success")
    return redirect(url_for("staff.shifts", week=week) if week else url_for("staff.shifts"))
