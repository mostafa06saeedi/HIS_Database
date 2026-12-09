"""
Read-only queries for the dashboard, bed board and sidebar counters.

Each function loads what it needs in as few queries as possible, so pages
stay quick on a remote SQL Server too.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import joinedload, selectinload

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
    Prescription,
    PrescriptionItem,
    PrescriptionSafetyAlert,
    Storage,
    SurgeryRecord,
)
from app.models.inventory import LOW_STOCK_THRESHOLD


def sidebar_counts():
    """All sidebar badge numbers in a single query."""
    def count(model, *conditions):
        return select(func.count()).select_from(model).where(*conditions).scalar_subquery()

    row = db.session.execute(select(
        count(Alert, Alert.status != "Resolved").label("iot"),
        count(LabAlert, LabAlert.status != "Resolved").label("lab"),
        count(PrescriptionSafetyAlert, PrescriptionSafetyAlert.acknowledgedAt.is_(None)).label("safety"),
        count(Prescription, Prescription.status == "Pending").label("rx"),
        count(Storage, Storage.inventory < LOW_STOCK_THRESHOLD).label("stock"),
        count(SurgeryRecord, SurgeryRecord.status == "InProgress").label("or_"),
    )).one()
    counts = dict(row._mapping)
    counts["or"] = counts.pop("or_")
    counts["alerts_total"] = counts["iot"] + counts["lab"] + counts["safety"]
    return counts


# ---------------------------------------------------------------- beds

def bed_summary():
    counts = {"Free": 0, "Reserved": 0, "Occupied": 0}
    for status, n in db.session.execute(select(Bed.status, func.count(Bed.id)).group_by(Bed.status)):
        counts[status or "Free"] = counts.get(status or "Free", 0) + n
    total = sum(counts.values())
    return {
        "total": total,
        "free": counts["Free"],
        "reserved": counts["Reserved"],
        "occupied": counts["Occupied"],
        "occupancy": round(100.0 * counts["Occupied"] / total) if total else 0,
    }


def department_occupancy():
    rows = db.session.execute(
        select(Department.id, Department.name, Bed.status, func.count(Bed.id))
        .join(Bed, Bed.departmentID == Department.id)
        .group_by(Department.id, Department.name, Bed.status)
    ).all()
    by_dept = {}
    for dept_id, name, status, n in rows:
        entry = by_dept.setdefault(dept_id, {"name": name, "Free": 0, "Reserved": 0, "Occupied": 0})
        entry[status or "Free"] = entry.get(status or "Free", 0) + n
    result = []
    for entry in by_dept.values():
        entry["total"] = entry["Free"] + entry["Reserved"] + entry["Occupied"]
        entry["occupancy"] = round(100.0 * entry["Occupied"] / entry["total"]) if entry["total"] else 0
        result.append(entry)
    return sorted(result, key=lambda e: e["name"] or "")


def bed_board():
    """Departments -> beds -> current occupant."""
    active = {
        a.bedID: a
        for a in Admission.query.options(joinedload(Admission.patient), joinedload(Admission.employee))
        .filter(Admission.exitdate.is_(None)).all()
        if a.bedID is not None
    }
    beds_by_dept = defaultdict(list)
    for bed in Bed.query.order_by(Bed.id).all():
        beds_by_dept[bed.departmentID].append(bed)
    board = []
    for dept in Department.query.order_by(Department.name).all():
        beds = beds_by_dept.get(dept.id)
        if not beds:
            continue
        occupied = sum(1 for b in beds if b.status == "Occupied")
        board.append({
            "department": dept,
            "cells": [{"bed": b, "admission": active.get(b.id)} for b in beds],
            "occupied": occupied,
            "total": len(beds),
            "occupancy": round(100.0 * occupied / len(beds)),
        })
    return board


# ------------------------------------------------------------ dashboard

def dashboard_numbers():
    today = date.today()
    beds = bed_summary()
    outstanding = 0.0
    for patient_amount, paid in db.session.execute(
        select(Invoice.patientAmount, Invoice.paidAmount).where(Invoice.status != "Paid")
    ):
        outstanding += max((patient_amount or 0) - (paid or 0), 0)
    return {
        "beds": beds,
        "inpatients": Admission.query.filter(Admission.exitdate.is_(None)).count(),
        "admitted_today": Admission.query.filter(Admission.entrydate == today).count(),
        "appointments_today": Appointment.query.filter(Appointment.date == today).count(),
        "outstanding": round(outstanding, 2),
    }


def admissions_trend(days=30):
    end = date.today()
    window = [end - timedelta(days=i) for i in range(days - 1, -1, -1)]
    admitted = Counter(d for (d,) in db.session.execute(
        select(Admission.entrydate).where(Admission.entrydate >= window[0])))
    discharged = Counter(d for (d,) in db.session.execute(
        select(Admission.exitdate).where(Admission.exitdate >= window[0])))
    return {
        "type": "line",
        "labels": [d.strftime("%d %b") for d in window],
        "datasets": [
            {"label": "Admissions", "data": [admitted.get(d, 0) for d in window], "tone": "cyan"},
            {"label": "Discharges", "data": [discharged.get(d, 0) for d in window], "tone": "good"},
        ],
    }


def open_alerts(limit=8):
    """Unresolved vital-sign, lab and prescription alerts, newest first."""
    items = []
    vitals = (
        Alert.query.options(joinedload(Alert.log).joinedload(Log.device))
        .filter(Alert.status != "Resolved")
        .order_by(Alert.createdtime.desc()).limit(limit).all()
    )
    for alert in vitals:
        log = alert.log
        items.append({
            "kind": "Vitals",
            "severity": alert.severity,
            "text": f"{log.type} {log.value:g} {log.unit or ''}".strip() if log and log.value is not None else "Sensor reading",
            "detail": log.device.type if log and log.device else "",
            "when": alert.createdtime,
            "endpoint": "iot.alerts",
        })
    labs = (
        LabAlert.query.options(joinedload(LabAlert.lab_result).joinedload(LabResult.reference_range))
        .filter(LabAlert.status != "Resolved")
        .order_by(LabAlert.createdAt.desc(), LabAlert.id.desc()).limit(limit).all()
    )
    for alert in labs:
        result = alert.lab_result
        ref = result.reference_range if result else None
        items.append({
            "kind": "Lab",
            "severity": alert.severity,
            "text": f"{ref.type if ref else 'Result'} {result.value if result else ''}".strip(),
            "detail": "outside reference range",
            "when": datetime.combine(alert.createdAt, datetime.min.time()) if alert.createdAt else None,
            "endpoint": "lab.alerts",
        })
    safety = (
        PrescriptionSafetyAlert.query
        .options(joinedload(PrescriptionSafetyAlert.item).joinedload(PrescriptionItem.drug))
        .filter(PrescriptionSafetyAlert.acknowledgedAt.is_(None))
        .order_by(PrescriptionSafetyAlert.createdAt.desc()).limit(limit).all()
    )
    for alert in safety:
        drug = alert.item.drug.name if alert.item and alert.item.drug else "drug"
        items.append({
            "kind": "Prescription",
            "severity": {"Severe": "Critical", "Minor": "Normal"}.get(alert.severity, "Moderate"),
            "text": f"{'Allergy' if alert.alertType == 'Allergy' else 'Interaction'}: {drug}",
            "detail": alert.message or "",
            "when": alert.createdAt,
            "endpoint": "safety.index",
        })
    items.sort(key=lambda i: i["when"] or datetime.min, reverse=True)
    return items[:limit]


def todays_appointments(limit=10):
    return (
        Appointment.query.options(
            joinedload(Appointment.patient), joinedload(Appointment.employee), joinedload(Appointment.department)
        )
        .filter(Appointment.date == date.today())
        .order_by(Appointment.time).limit(limit).all()
    )


def upcoming_surgeries(limit=5):
    return (
        SurgeryRecord.query.options(joinedload(SurgeryRecord.patient), joinedload(SurgeryRecord.operating_room))
        .filter(SurgeryRecord.status.in_(["Scheduled", "InProgress"]))
        .order_by(SurgeryRecord.scheduledStart).limit(limit).all()
    )


def latest_vitals(limit=6):
    """Last reading of each measurement for patients wearing a device."""
    assignments = (
        DeviceTransfer.query.options(joinedload(DeviceTransfer.patient), joinedload(DeviceTransfer.device))
        .filter(DeviceTransfer.unassignedAt.is_(None), DeviceTransfer.patientID.isnot(None))
        .order_by(DeviceTransfer.assignedAt.desc()).limit(limit).all()
    )
    if not assignments:
        return []
    device_ids = [a.iotdeviceID for a in assignments]
    logs = (
        Log.query.options(selectinload(Log.alerts))
        .filter(Log.deviceID.in_(device_ids))
        .order_by(Log.timestamp.desc()).limit(len(device_ids) * 12).all()
    )
    by_device = defaultdict(dict)
    for entry in logs:
        by_device[entry.deviceID].setdefault(entry.type, entry)
    rows = []
    for a in assignments:
        readings = list(by_device.get(a.iotdeviceID, {}).values())
        if not readings:
            continue
        rows.append({
            "assignment": a,
            "readings": readings[:4],
            "last": max((r.timestamp for r in readings if r.timestamp), default=None),
            "alarm": any(alert.status != "Resolved" for r in readings for alert in r.alerts),
        })
    return rows
