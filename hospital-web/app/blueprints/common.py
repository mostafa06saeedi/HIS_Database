"""Small helpers shared by several blueprints (select choices, redirects...)."""
from datetime import time
from urllib.parse import urlparse

from flask import current_app, flash, redirect, request, url_for
from sqlalchemy.orm import joinedload

from app.extensions import db
from app.models import (
    Admission,
    Appointment,
    Bed,
    Department,
    Doctor,
    Drug,
    Employee,
    ICDDisease,
    IsCritical,
    Patient,
    PaymentMethod,
    Storage,
    Surgeon,
)


def patient_choices(blank=None):
    choices = [
        (p.nationalID, f"{p.name} ({p.nationalID})")
        for p in Patient.query.order_by(Patient.name).all()
    ]
    return ([("", blank)] if blank else []) + choices


def doctor_choices(blank=None):
    doctors = (
        Employee.query.options(joinedload(Employee.doctor_profile))
        .join(Doctor, Doctor.employeeID == Employee.id)
        .order_by(Employee.name)
        .all()
    )
    choices = []
    for e in doctors:
        specialty = e.doctor_profile.specialization if e.doctor_profile else None
        choices.append((e.id, f"{e.name} ({specialty})" if specialty else e.name))
    return ([(0, blank)] if blank else []) + choices


def surgeon_choices(blank=None):
    surgeons = (
        Employee.query.join(Surgeon, Surgeon.employeeID == Employee.id)
        .order_by(Employee.name)
        .all()
    )
    choices = [(e.id, e.name) for e in surgeons]
    return ([(0, blank)] if blank else []) + choices


def employee_choices(blank=None):
    choices = [(e.id, e.name) for e in Employee.query.order_by(Employee.name).all()]
    return ([(0, blank)] if blank else []) + choices


def department_choices(blank=None):
    choices = [(d.id, d.name) for d in Department.query.order_by(Department.name).all()]
    return ([(0, blank)] if blank else []) + choices


def drug_choices(blank=None):
    choices = [(d.id, d.name) for d in Drug.query.order_by(Drug.name).all()]
    return ([(0, blank)] if blank else []) + choices


def icd_choices(blank=None):
    choices = [(d.id, f"{d.code} {d.name}") for d in ICDDisease.query.order_by(ICDDisease.code).all()]
    return ([(0, blank)] if blank else []) + choices


def reference_choices(blank=None):
    choices = [(r.id, f"{r.type} ({r.range_label})") for r in IsCritical.query.order_by(IsCritical.type).all()]
    return ([(0, blank)] if blank else []) + choices


def storage_choices(blank=None):
    choices = [(s.id, f"{s.name} ({s.inventory or 0} in stock)") for s in Storage.query.order_by(Storage.name).all()]
    return ([(0, blank)] if blank else []) + choices


def payment_method_choices(blank=None):
    choices = [(m.id, m.type) for m in PaymentMethod.query.order_by(PaymentMethod.id).all()]
    return ([(0, blank)] if blank else []) + choices


def free_bed_choices():
    free_beds = (
        Bed.query.options(joinedload(Bed.department))
        .filter(Bed.status == "Free")
        .order_by(Bed.departmentID, Bed.id)
        .all()
    )
    return [(b.id, b.label) for b in free_beds]


def active_admission_choices(blank=None):
    rows = (
        Admission.query.options(joinedload(Admission.patient))
        .filter(Admission.exitdate.is_(None))
        .order_by(Admission.entrydate.desc())
        .all()
    )
    choices = [(a.id, f"#{a.id} {a.patient.name if a.patient else '-'}, bed {a.bedID}") for a in rows]
    return ([(0, blank)] if blank else []) + choices


def encounter_choices(patient_id):
    """Appointments + admissions of one patient (for diagnosis/lab/Rx forms)."""
    appointments = (
        Appointment.query.options(joinedload(Appointment.department))
        .filter_by(patientID=patient_id)
        .order_by(Appointment.date.desc())
        .all()
    )
    admissions = (
        Admission.query.filter_by(patientID=patient_id)
        .order_by(Admission.entrydate.desc())
        .all()
    )
    choices = [("", "Select a visit")]
    choices += [
        (f"adm-{a.id}", f"Admission #{a.id}, {a.entrydate}, {a.reason or 'inpatient stay'}" + (" (current)" if a.is_active else ""))
        for a in admissions
    ]
    choices += [
        (f"apt-{a.id}", f"Appointment #{a.id}, {a.date} {a.time.strftime('%H:%M') if a.time else ''}, {a.department.name if a.department else ''}")
        for a in appointments
    ]
    return choices


def split_encounter(value):
    """'adm-12' -> (None, 12); 'apt-7' -> (7, None)."""
    if not value or "-" not in value:
        return None, None
    kind, _, raw = value.partition("-")
    try:
        number = int(raw)
    except ValueError:
        return None, None
    if kind == "adm":
        return None, number
    if kind == "apt":
        return number, None
    return None, None


def time_slots(start_hour=8, end_hour=18, step_minutes=15):
    slots = []
    minutes = start_hour * 60
    while minutes < end_hour * 60:
        slot = time(minutes // 60, minutes % 60)
        slots.append((slot.strftime("%H:%M"), slot.strftime("%H:%M")))
        minutes += step_minutes
    return slots


def flash_form_errors(form):
    for field_name, errors in form.errors.items():
        field = getattr(form, field_name, None)
        label = field.label.text if field is not None and hasattr(field, "label") else field_name
        for error in errors:
            flash(f"{label}: {error}", "error")


def redirect_back(default_endpoint, **values):
    target = request.form.get("next") or request.args.get("next") or request.referrer
    if target:
        parsed = urlparse(target)
        if not parsed.netloc or parsed.netloc == request.host:
            return redirect(target)
    return redirect(url_for(default_endpoint, **values))


def page_arg():
    try:
        return max(1, int(request.args.get("page", 1)))
    except ValueError:
        return 1


def page_size():
    return current_app.config.get("PAGE_SIZE", 25)


def get_or_404(model, ident):
    return db.get_or_404(model, ident)
