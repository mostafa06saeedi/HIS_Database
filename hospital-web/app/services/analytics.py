"""
Read-only analytics for the dashboard, notification centre and reports.

Everything here works on both SQL Server and SQLite: aggregation that
would need dialect-specific date functions is done in Python over a
bounded date window instead.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, select

from app.extensions import db
from app.models import (
    Admission,
    Alert,
    Appointment,
    Bed,
    Department,
    DeviceTransfer,
    Invoice,
    LabAlert,
    LabResult,
    Log,
    Payment,
    Prescription,
    PrescriptionSafetyAlert,
    Storage,
    SurgeryRecord,
)
from app.models.inventory import LOW_STOCK_THRESHOLD


def _day_range(days, end=None):
    end = end or date.today()
    return [end - timedelta(days=offset) for offset in range(days - 1, -1, -1)]


def _label(day):
    return day.strftime("%b %d")


# ---------------------------------------------------------------------------
# Beds
# ---------------------------------------------------------------------------

def bed_summary():
    counts = {"Free": 0, "Reserved": 0, "Occupied": 0}
    for status, count in db.session.execute(
        select(Bed.status, func.count(Bed.id)).group_by(Bed.status)
    ):
        counts[status or "Free"] = counts.get(status or "Free", 0) + count
    total = sum(counts.values())
    occupancy = round(100.0 * counts["Occupied"] / total) if total else 0
    return {
        "total": total,
        "free": counts["Free"],
        "reserved": counts["Reserved"],
        "occupied": counts["Occupied"],
        "occupancy": occupancy,
    }


def department_occupancy():
    rows = db.session.execute(
        select(Department.id, Department.name, Bed.status, func.count(Bed.id))
        .join(Bed, Bed.departmentID == Department.id)
        .group_by(Department.id, Department.name, Bed.status)
    ).all()
    by_dept = {}
    for dept_id, name, status, count in rows:
        entry = by_dept.setdefault(
            dept_id, {"id": dept_id, "name": name, "Free": 0, "Reserved": 0, "Occupied": 0}
        )
        entry[status or "Free"] = entry.get(status or "Free", 0) + count
    result = []
    for entry in by_dept.values():
        total = entry["Free"] + entry["Reserved"] + entry["Occupied"]
        entry["total"] = total
        entry["occupancy"] = round(100.0 * entry["Occupied"] / total) if total else 0
        result.append(entry)
    result.sort(key=lambda e: e["name"] or "")
    return result


def bed_board():
    """Departments -> beds -> current occupant, for the live board."""
    active_by_bed = {
        a.bedID: a
        for a in Admission.query.filter(Admission.exitdate.is_(None)).all()
        if a.bedID is not None
    }
    board = []
    beds_by_dept = defaultdict(list)
    for bed in Bed.query.order_by(Bed.id).all():
        beds_by_dept[bed.departmentID].append(bed)
    for dept in Department.query.order_by(Department.name).all():
        beds = beds_by_dept.get(dept.id)
        if not beds:
            continue
        cells = [{"bed": bed, "admission": active_by_bed.get(bed.id)} for bed in beds]
        occupied = sum(1 for bed in beds if bed.status == "Occupied")
        board.append({
            "department": dept,
            "cells": cells,
            "occupied": occupied,
            "total": len(beds),
            "occupancy": round(100.0 * occupied / len(beds)) if beds else 0,
        })
    return board


# ---------------------------------------------------------------------------
# Time series
# ---------------------------------------------------------------------------

def admissions_trend(days=14):
    window = _day_range(days)
    start = window[0]
    admitted = Counter(
        d for (d,) in db.session.execute(
            select(Admission.entrydate).where(Admission.entrydate >= start)
        )
    )
    discharged = Counter(
        d for (d,) in db.session.execute(
            select(Admission.exitdate).where(Admission.exitdate >= start)
        )
    )
    return {
        "labels": [_label(d) for d in window],
        "admissions": [admitted.get(d, 0) for d in window],
        "discharges": [discharged.get(d, 0) for d in window],
    }


def appointments_outlook(back=6, ahead=7):
    """Appointments per day from `back` days ago to `ahead` days ahead, by status."""
    start = date.today() - timedelta(days=back)
    window = [start + timedelta(days=i) for i in range(back + ahead + 1)]
    rows = db.session.execute(
        select(Appointment.date, Appointment.status).where(
            Appointment.date >= window[0], Appointment.date <= window[-1]
        )
    ).all()
    series = {status: Counter() for status in ("Scheduled", "Rescheduled", "Completed", "Cancelled")}
    for day, status in rows:
        series.setdefault(status or "Scheduled", Counter())[day] += 1
    return {
        "labels": [_label(d) for d in window],
        "today_index": back,
        "series": {status: [counter.get(d, 0) for d in window] for status, counter in series.items()},
    }


def revenue_trend(days=14):
    window = _day_range(days)
    start = datetime.combine(window[0], datetime.min.time())
    totals = Counter()
    for amount, when in db.session.execute(
        select(Payment.amount, Payment.date).where(Payment.date >= start)
    ):
        if when is not None:
            totals[when.date() if isinstance(when, datetime) else when] += amount or 0
    return {
        "labels": [_label(d) for d in window],
        "values": [round(totals.get(d, 0), 2) for d in window],
    }


def sparkline(values):
    """Normalise a list of numbers to an SVG polyline in a 100x28 box."""
    if not values:
        return ""
    high = max(values) or 1
    low = min(values)
    span = (high - low) or 1
    step = 100.0 / max(len(values) - 1, 1)
    points = []
    for index, value in enumerate(values):
        x = round(index * step, 2)
        y = round(26 - 24.0 * (value - low) / span, 2)
        points.append(f"{x},{y}")
    return " ".join(points)


# ---------------------------------------------------------------------------
# Alerts / notifications
# ---------------------------------------------------------------------------

def open_alert_counts():
    iot = dict(
        db.session.execute(
            select(Alert.severity, func.count(Alert.id))
            .where(Alert.status != "Resolved")
            .group_by(Alert.severity)
        ).all()
    )
    lab_open = LabAlert.query.filter(LabAlert.status != "Resolved").count()
    safety_open = PrescriptionSafetyAlert.query.filter(
        PrescriptionSafetyAlert.acknowledgedAt.is_(None)
    ).count()
    return {
        "iot": sum(iot.values()),
        "iot_by_severity": {
            "Critical": iot.get("Critical", 0),
            "Moderate": iot.get("Moderate", 0),
            "Normal": iot.get("Normal", 0),
        },
        "lab": lab_open,
        "safety": safety_open,
        "total": sum(iot.values()) + lab_open + safety_open,
    }


def notification_feed(limit=8):
    items = []
    for alert in (
        Alert.query.filter(Alert.status != "Resolved")
        .order_by(Alert.createdtime.desc())
        .limit(limit)
    ):
        log = alert.log
        title = f"{log.type} {log.value:g} {log.unit or ''}".strip() if log and log.value is not None else "Sensor alert"
        items.append({
            "kind": "iot",
            "severity": alert.severity or "Moderate",
            "title": title,
            "meta": (log.device.type if log and log.device else "IoT device"),
            "when": alert.createdtime,
            "endpoint": ("iot.alerts", {}),
        })
    for alert in (
        LabAlert.query.filter(LabAlert.status != "Resolved")
        .order_by(LabAlert.createdAt.desc(), LabAlert.id.desc())
        .limit(limit)
    ):
        result = alert.lab_result
        ref = result.reference_range if result else None
        title = f"{ref.type if ref else 'Lab'} result {result.value if result else ''}".strip()
        items.append({
            "kind": "lab",
            "severity": alert.severity or "Critical",
            "title": title,
            "meta": "Lab alert · " + (alert.doctor.employee.name if alert.doctor and alert.doctor.employee else "unassigned"),
            "when": datetime.combine(alert.createdAt, datetime.min.time()) if alert.createdAt else None,
            "endpoint": ("lab.alerts", {}),
        })
    for alert in (
        PrescriptionSafetyAlert.query.filter(PrescriptionSafetyAlert.acknowledgedAt.is_(None))
        .order_by(PrescriptionSafetyAlert.createdAt.desc())
        .limit(limit)
    ):
        drug = alert.item.drug.name if alert.item and alert.item.drug else "drug"
        items.append({
            "kind": "safety",
            "severity": {"Severe": "Critical", "Minor": "Normal"}.get(alert.severity, "Moderate"),
            "title": f"{alert.alertType or 'Safety'} · {drug}",
            "meta": alert.message or "Prescription safety alert",
            "when": alert.createdAt,
            "endpoint": ("safety.index", {}),
        })
    items.sort(key=lambda i: i["when"] or datetime.min, reverse=True)
    return items[:limit]


# ---------------------------------------------------------------------------
# Dashboard helpers
# ---------------------------------------------------------------------------

def kpis():
    today = date.today()
    beds = bed_summary()
    alerts = open_alert_counts()
    week = _day_range(7)

    admissions_week = Counter(
        d for (d,) in db.session.execute(
            select(Admission.entrydate).where(Admission.entrydate >= week[0])
        )
    )
    appointments_week = Counter(
        d for (d,) in db.session.execute(
            select(Appointment.date).where(Appointment.date >= week[0], Appointment.date <= today)
        )
    )
    revenue = revenue_trend(7)

    month_start = datetime.combine(today.replace(day=1), datetime.min.time())
    collected_month = db.session.execute(
        select(func.coalesce(func.sum(Payment.amount), 0)).where(Payment.date >= month_start)
    ).scalar() or 0
    outstanding = 0.0
    for patient_amount, paid in db.session.execute(
        select(Invoice.patientAmount, Invoice.paidAmount).where(Invoice.status != "Paid")
    ):
        outstanding += max((patient_amount or 0) - (paid or 0), 0)

    return {
        "beds": beds,
        "alerts": alerts,
        "active_admissions": Admission.query.filter(Admission.exitdate.is_(None)).count(),
        "admissions_today": admissions_week.get(today, 0),
        "admissions_spark": sparkline([admissions_week.get(d, 0) for d in week]),
        "appointments_today": Appointment.query.filter(Appointment.date == today).count(),
        "appointments_waiting": Appointment.query.filter(
            Appointment.date == today,
            Appointment.checkInTime.isnot(None),
            Appointment.serviceStartTime.is_(None),
            Appointment.status.notin_(["Cancelled", "Completed"]),
        ).count(),
        "appointments_spark": sparkline([appointments_week.get(d, 0) for d in week]),
        "pending_prescriptions": Prescription.query.filter(Prescription.status == "Pending").count(),
        "low_stock": Storage.query.filter(Storage.inventory < LOW_STOCK_THRESHOLD).count(),
        "surgeries_live": SurgeryRecord.query.filter(SurgeryRecord.status == "InProgress").count(),
        "collected_month": collected_month,
        "outstanding": round(outstanding, 2),
        "revenue_spark": sparkline(revenue["values"]),
    }


def todays_appointments(limit=8):
    return (
        Appointment.query.filter(Appointment.date == date.today())
        .order_by(Appointment.time)
        .limit(limit)
        .all()
    )


def upcoming_surgeries(limit=5):
    return (
        SurgeryRecord.query.filter(SurgeryRecord.status.in_(["Scheduled", "InProgress"]))
        .order_by(SurgeryRecord.scheduledStart)
        .limit(limit)
        .all()
    )


def monitored_patients(limit=4):
    """Latest vitals per actively-assigned device (the "live monitor" strip)."""
    assignments = (
        DeviceTransfer.query.filter(
            DeviceTransfer.unassignedAt.is_(None),
            DeviceTransfer.patientID.isnot(None),
        )
        .order_by(DeviceTransfer.assignedAt.desc())
        .all()
    )
    monitors = []
    seen_patients = set()
    for assignment in assignments:
        if assignment.patientID in seen_patients:
            continue
        logs = (
            Log.query.filter(Log.deviceID == assignment.iotdeviceID)
            .order_by(Log.timestamp.desc())
            .limit(24)
            .all()
        )
        if not logs:
            continue
        latest_by_type = {}
        history = defaultdict(list)
        for log in logs:
            latest_by_type.setdefault(log.type, log)
            history[log.type].append(log.value)
        primary_type = logs[0].type
        open_alert = any(
            alert.status != "Resolved" for log in logs for alert in log.alerts
        )
        seen_patients.add(assignment.patientID)
        monitors.append({
            "assignment": assignment,
            "device": assignment.device,
            "patient": assignment.patient,
            "latest": list(latest_by_type.values())[:3],
            "primary": latest_by_type[primary_type],
            "trend": sparkline(list(reversed(history[primary_type]))),
            "alarm": open_alert,
        })
        if len(monitors) >= limit:
            break
    return monitors


def recent_activity(limit=12):
    events = []
    horizon = date.today() - timedelta(days=21)
    for adm in Admission.query.filter(Admission.entrydate >= horizon).order_by(Admission.entrydate.desc()).limit(limit):
        events.append({
            "icon": "bed", "tone": "info",
            "title": f"{adm.patient.name if adm.patient else 'Patient'} admitted",
            "meta": f"Bed {adm.bedID} · {adm.reason or 'admission'}",
            "when": datetime.combine(adm.entrydate, datetime.min.time()),
            "endpoint": ("admissions.detail", {"admission_id": adm.id}),
        })
    for adm in Admission.query.filter(Admission.exitdate >= horizon).order_by(Admission.exitdate.desc()).limit(limit):
        events.append({
            "icon": "check-circle", "tone": "good",
            "title": f"{adm.patient.name if adm.patient else 'Patient'} discharged",
            "meta": f"after {adm.length_of_stay_days} day(s)",
            "when": datetime.combine(adm.exitdate, datetime.max.time().replace(microsecond=0)),
            "endpoint": ("admissions.detail", {"admission_id": adm.id}),
        })
    for result in LabResult.query.filter(LabResult.date >= horizon).order_by(LabResult.date.desc(), LabResult.id.desc()).limit(limit):
        flag = result.flag
        ref = result.reference_range
        events.append({
            "icon": "flask", "tone": "critical" if flag in ("low", "high") else "violet",
            "title": f"{ref.type if ref else 'Lab'} result: {result.value}",
            "meta": (flag.upper() + " · " if flag in ("low", "high") else "") + (result.request.type if result.request else "Lab"),
            "when": datetime.combine(result.date, datetime.min.time().replace(hour=12)),
            "endpoint": ("lab.detail", {"request_id": result.LabimagingrequestID}),
        })
    for payment in Payment.query.filter(Payment.date >= datetime.combine(horizon, datetime.min.time())).order_by(Payment.date.desc()).limit(limit):
        events.append({
            "icon": "wallet", "tone": "good",
            "title": f"Payment received · {payment.amount:,.0f}",
            "meta": f"Invoice #{payment.invoiceID} · {payment.patient.name if payment.patient else ''}",
            "when": payment.date,
            "endpoint": ("financial.detail", {"invoice_id": payment.invoiceID}),
        })
    for surgery in SurgeryRecord.query.filter(SurgeryRecord.actualStart.isnot(None)).order_by(SurgeryRecord.actualStart.desc()).limit(limit):
        events.append({
            "icon": "scalpel", "tone": "warn",
            "title": f"{surgery.procedureName or 'Surgery'} {surgery.status.lower() if surgery.status else ''}",
            "meta": surgery.patient.name if surgery.patient else "",
            "when": surgery.actualEnd or surgery.actualStart,
            "endpoint": ("surgery.index", {}),
        })
    events = [e for e in events if e["when"] is not None and e["when"] <= datetime.now() + timedelta(days=1)]
    events.sort(key=lambda e: e["when"], reverse=True)
    return events[:limit]
