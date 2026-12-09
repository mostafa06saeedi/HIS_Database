"""Reports: diagnoses, outcomes, department KPIs, workload and drug use."""
import csv
import io
from collections import Counter, defaultdict
from datetime import date

from flask import Response, abort, flash, redirect, render_template, url_for
from sqlalchemy import func
from sqlalchemy.orm import joinedload, selectinload

from app.blueprints.reports import bp
from app.extensions import db
from app.models import (
    Admission,
    Alert,
    Appointment,
    Bed,
    DailyDepartmentStats,
    Department,
    DoctorDiagnosis,
    Drug,
    ICDDisease,
    LabImagingRequest,
    Log,
    OperatingRoom,
    Patient,
    Prescription,
    PrescriptionItem,
    SurgeryRecord,
    TreatmentOutcome,
)
from app.services import ops


def _disease_frequency(limit=12):
    """vw_DiseaseFrequency."""
    count = func.count(DoctorDiagnosis.id)
    rows = (
        db.session.query(ICDDisease.code, ICDDisease.name, count)
        .join(DoctorDiagnosis, DoctorDiagnosis.icdID == ICDDisease.id)
        .group_by(ICDDisease.id, ICDDisease.code, ICDDisease.name)
        .order_by(count.desc(), ICDDisease.code)
        .limit(limit)
        .all()
    )
    return [{"code": code, "name": name, "count": n} for code, name, n in rows]


def _treatment_effectiveness():
    """vw_TreatmentEffectiveness."""
    rows = (
        db.session.query(ICDDisease.name, TreatmentOutcome.outcomeStatus, func.count(TreatmentOutcome.id))
        .join(DoctorDiagnosis, TreatmentOutcome.doctordiagnosisID == DoctorDiagnosis.id)
        .join(ICDDisease, DoctorDiagnosis.icdID == ICDDisease.id)
        .filter(TreatmentOutcome.outcomeStatus.isnot(None))
        .group_by(ICDDisease.name, TreatmentOutcome.outcomeStatus)
        .all()
    )
    by_disease = defaultdict(Counter)
    for disease, status, n in rows:
        by_disease[disease][status] += n
    result = []
    for disease, statuses in by_disease.items():
        total = sum(statuses.values())
        good = statuses.get("Recovered", 0) + statuses.get("Improved", 0)
        result.append({
            "disease": disease,
            "total": total,
            "statuses": statuses,
            "success": round(100.0 * good / total) if total else 0,
        })
    result.sort(key=lambda r: (-r["total"], r["disease"]))
    return result


def _admissions_with_beds():
    return Admission.query.options(
        joinedload(Admission.bed),
        selectinload(Admission.patient).selectinload(Patient.admissions),
    ).all()


def _department_kpis():
    """vw_KPI_ReadmissionRate + vw_KPI_AvgLengthOfStay + vw_KPI_AvgWaitTime."""
    admissions = _admissions_with_beds()
    waits_by_dept = defaultdict(list)
    timed = Appointment.query.filter(
        Appointment.checkInTime.isnot(None), Appointment.serviceStartTime.isnot(None)
    )
    for appointment in timed:
        if appointment.wait_minutes is not None:
            waits_by_dept[appointment.departmentID].append(appointment.wait_minutes)
    rows = []
    for dept in Department.query.order_by(Department.name).all():
        closed = [a for a in admissions if a.bed and a.bed.departmentID == dept.id and a.exitdate is not None]
        readmissions = sum(1 for a in closed if a.is_readmission_30day)
        stays = [a.length_of_stay_days for a in closed if a.length_of_stay_days is not None]
        waits = waits_by_dept.get(dept.id, [])
        if not closed and not waits:
            continue
        rows.append({
            "department": dept.name,
            "totalAdmissions": len(closed),
            "readmissions30Day": readmissions,
            "readmissionRatePercent": round(100.0 * readmissions / len(closed), 1) if closed else None,
            "avgLengthOfStayDays": round(sum(stays) / len(stays), 1) if stays else None,
            "avgWaitMinutes": round(sum(waits) / len(waits), 1) if waits else None,
        })
    return rows


def _busiest_departments():
    """vw_BusiestDepartments."""
    admissions = Counter(
        dept_id for (dept_id,) in db.session.query(Bed.departmentID).join(Admission, Admission.bedID == Bed.id)
    )
    appointments = dict(
        db.session.query(Appointment.departmentID, func.count(Appointment.id)).group_by(Appointment.departmentID).all()
    )
    surgeries = Counter(
        dept_id
        for (dept_id,) in db.session.query(OperatingRoom.departmentID).join(
            SurgeryRecord, SurgeryRecord.operatingRoomID == OperatingRoom.id
        )
    )
    rows = []
    for dept in Department.query.order_by(Department.name).all():
        rows.append({
            "department": dept.name,
            "totalAdmissions": admissions.get(dept.id, 0),
            "totalAppointments": appointments.get(dept.id, 0),
            "totalSurgeries": surgeries.get(dept.id, 0),
            "workload": admissions.get(dept.id, 0) + appointments.get(dept.id, 0) + surgeries.get(dept.id, 0),
        })
    rows.sort(key=lambda r: r["workload"], reverse=True)
    return rows


def _drug_consumption(limit=12):
    """vw_DrugConsumptionReport."""
    quantity = func.coalesce(func.sum(PrescriptionItem.quantity), 0)
    rows = (
        db.session.query(Drug.name, quantity, func.count(func.distinct(Prescription.patientID)))
        .join(PrescriptionItem, PrescriptionItem.drugID == Drug.id)
        .join(Prescription, PrescriptionItem.prescriptionID == Prescription.id)
        .filter(Prescription.status == "Dispensed")
        .group_by(Drug.id, Drug.name)
        .order_by(quantity.desc(), Drug.name)
        .limit(limit)
        .all()
    )
    return [
        {"drug": name, "totalQuantityDispensed": int(qty or 0), "distinctPatients": patients}
        for name, qty, patients in rows
    ]


def _alert_frequency():
    count = func.count(Alert.id)
    return (
        db.session.query(Log.type, count)
        .join(Alert, Alert.logID == Log.id)
        .group_by(Log.type)
        .order_by(count.desc())
        .all()
    )


def _lab_turnaround():
    """Request date -> first result date, in days, per request type."""
    buckets = defaultdict(list)
    completed = LabImagingRequest.query.options(selectinload(LabImagingRequest.results)).filter(
        LabImagingRequest.status == "Completed"
    )
    for request in completed:
        result_dates = [r.date for r in request.results if r.date]
        if request.date and result_dates:
            buckets[request.type or "Lab"].append((min(result_dates) - request.date).days)
    return {kind: round(sum(v) / len(v), 1) for kind, v in buckets.items() if v}


def _occupancy_history():
    rows = db.session.query(
        DailyDepartmentStats.statDate,
        func.sum(DailyDepartmentStats.occupiedBeds),
        func.sum(DailyDepartmentStats.totalBeds),
    ).group_by(DailyDepartmentStats.statDate).order_by(DailyDepartmentStats.statDate).all()
    return {
        "labels": [day.strftime("%d %b") for day, _, _ in rows],
        "values": [round(100.0 * (occupied or 0) / total, 1) if total else 0 for _, occupied, total in rows],
    }


@bp.route("/")
def index():
    disease = _disease_frequency()
    busiest = _busiest_departments()
    occupancy = _occupancy_history()
    snapshot = (
        DailyDepartmentStats.query.options(joinedload(DailyDepartmentStats.department))
        .filter(DailyDepartmentStats.statDate == date.today())
        .order_by(DailyDepartmentStats.departmentID)
        .all()
    )
    charts = {
        "disease": {
            "type": "bar", "horizontal": True,
            "labels": [f"{r['code']} {r['name'][:32]}" for r in disease],
            "datasets": [{"label": "Diagnoses", "data": [r["count"] for r in disease], "tone": "cyan"}],
        },
        "workload": {
            "type": "bar", "stacked": True,
            "labels": [r["department"] for r in busiest],
            "datasets": [
                {"label": "Appointments", "data": [r["totalAppointments"] for r in busiest], "tone": "cyan"},
                {"label": "Admissions", "data": [r["totalAdmissions"] for r in busiest], "tone": "violet"},
                {"label": "Surgeries", "data": [r["totalSurgeries"] for r in busiest], "tone": "warn"},
            ],
        },
        "occupancy": {
            "type": "line",
            "labels": occupancy["labels"],
            "datasets": [{"label": "Occupancy %", "data": occupancy["values"], "tone": "critical"}],
        },
    }
    return render_template(
        "reports/index.html",
        disease_frequency=disease,
        treatment_effectiveness=_treatment_effectiveness(),
        department_kpis=_department_kpis(),
        busiest_departments=busiest,
        drug_consumption=_drug_consumption(),
        alert_frequency=_alert_frequency(),
        lab_turnaround=_lab_turnaround(),
        daily_snapshot=snapshot,
        charts=charts,
    )


@bp.route("/refresh-daily-stats", methods=["POST"])
def refresh_daily_stats():
    """Application-level run of sp_RefreshDailyDepartmentStats (normally a nightly job)."""
    ops.refresh_daily_department_stats(date.today())
    flash("Today's department snapshot refreshed.", "success")
    return redirect(url_for("reports.index"))


EXPORTS = {
    "disease-frequency": (_disease_frequency, ["code", "name", "count"]),
    "department-kpis": (_department_kpis, ["department", "totalAdmissions", "readmissions30Day",
                                            "readmissionRatePercent", "avgLengthOfStayDays", "avgWaitMinutes"]),
    "busiest-departments": (_busiest_departments, ["department", "totalAdmissions", "totalAppointments",
                                                    "totalSurgeries", "workload"]),
    "drug-consumption": (_drug_consumption, ["drug", "totalQuantityDispensed", "distinctPatients"]),
}


@bp.route("/export/<name>.csv")
def export(name):
    if name not in EXPORTS:
        abort(404)
    producer, columns = EXPORTS[name]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in producer():
        writer.writerow(row)
    return Response(
        buffer.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={name}-{date.today()}.csv"},
    )
