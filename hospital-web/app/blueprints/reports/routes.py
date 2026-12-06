"""Phase 2 §1 §3 §4 §6 — analytics & management reporting."""
import csv
import io
from collections import Counter, defaultdict
from datetime import date

from flask import Response, abort, flash, redirect, render_template, url_for

from app.blueprints.reports import bp
from app.extensions import db
from app.models import (
    Admission,
    Alert,
    Appointment,
    DailyDepartmentStats,
    Department,
    DoctorDiagnosis,
    LabImagingRequest,
    Prescription,
    PrescriptionItem,
    SurgeryRecord,
    TreatmentOutcome,
)
from app.services import ops

OUTCOME_ORDER = ["Recovered", "Improved", "Unchanged", "Worsened", "Relapsed", "Deceased", "ReferredOut"]
OUTCOME_TONES = {
    "Recovered": "good", "Improved": "cyan", "Unchanged": "warn", "Worsened": "critical",
    "Relapsed": "violet", "Deceased": "muted", "ReferredOut": "info",
}


def _disease_frequency(limit=12):
    """vw_DiseaseFrequency."""
    counts = Counter()
    names = {}
    for diagnosis in DoctorDiagnosis.query.all():
        if diagnosis.icd:
            counts[diagnosis.icd.id] += 1
            names[diagnosis.icd.id] = (diagnosis.icd.code, diagnosis.icd.name)
    rows = [
        {"code": names[icd][0], "name": names[icd][1], "count": count}
        for icd, count in counts.most_common(limit)
    ]
    return rows


def _treatment_effectiveness():
    """vw_TreatmentEffectiveness."""
    by_disease = defaultdict(Counter)
    for outcome in TreatmentOutcome.query.all():
        if outcome.outcomeStatus and outcome.diagnosis and outcome.diagnosis.icd:
            by_disease[outcome.diagnosis.icd.name][outcome.outcomeStatus] += 1
    rows = []
    for disease, statuses in sorted(by_disease.items()):
        total = sum(statuses.values())
        good = statuses.get("Recovered", 0) + statuses.get("Improved", 0)
        rows.append({
            "disease": disease,
            "total": total,
            "statuses": statuses,
            "success": round(100.0 * good / total) if total else 0,
        })
    rows.sort(key=lambda r: -r["total"])
    return rows


def _department_kpis():
    """vw_KPI_ReadmissionRate + vw_KPI_AvgLengthOfStay + vw_KPI_AvgWaitTime."""
    admissions = Admission.query.all()
    appointments = Appointment.query.all()
    rows = []
    for dept in Department.query.order_by(Department.name).all():
        closed = [a for a in admissions if a.bed and a.bed.departmentID == dept.id and a.exitdate is not None]
        readmissions = sum(1 for a in closed if a.is_readmission_30day)
        stays = [a.length_of_stay_days for a in closed if a.length_of_stay_days is not None]
        waits = [ap.wait_minutes for ap in appointments if ap.departmentID == dept.id and ap.wait_minutes is not None]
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
    admissions = Admission.query.all()
    surgeries = SurgeryRecord.query.all()
    rows = []
    for dept in Department.query.order_by(Department.name).all():
        total_admissions = sum(1 for a in admissions if a.bed and a.bed.departmentID == dept.id)
        total_appointments = Appointment.query.filter(Appointment.departmentID == dept.id).count()
        total_surgeries = sum(1 for s in surgeries if s.operating_room and s.operating_room.departmentID == dept.id)
        rows.append({
            "department": dept.name,
            "totalAdmissions": total_admissions,
            "totalAppointments": total_appointments,
            "totalSurgeries": total_surgeries,
            "workload": total_admissions + total_appointments + total_surgeries,
        })
    rows.sort(key=lambda r: r["workload"], reverse=True)
    return rows


def _drug_consumption(limit=12):
    """vw_DrugConsumptionReport."""
    totals = Counter()
    patients = defaultdict(set)
    names = {}
    for item in PrescriptionItem.query.join(Prescription).filter(Prescription.status == "Dispensed").all():
        if not item.drug:
            continue
        totals[item.drug.id] += item.quantity or 0
        names[item.drug.id] = item.drug.name
        if item.prescription and item.prescription.patientID:
            patients[item.drug.id].add(item.prescription.patientID)
    return [
        {"drug": names[drug_id], "totalQuantityDispensed": qty, "distinctPatients": len(patients[drug_id])}
        for drug_id, qty in totals.most_common(limit)
    ]


def _alert_frequency():
    counts = Counter()
    for alert in Alert.query.all():
        if alert.log:
            counts[alert.log.type] += 1
    return counts.most_common()


def _lab_turnaround():
    """Request date -> first result date, in days, per request type."""
    buckets = defaultdict(list)
    for request in LabImagingRequest.query.filter(LabImagingRequest.status == "Completed").all():
        result_dates = [r.date for r in request.results if r.date]
        if request.date and result_dates:
            buckets[request.type or "Lab"].append((min(result_dates) - request.date).days)
    return {kind: round(sum(v) / len(v), 1) for kind, v in buckets.items() if v}


def _occupancy_history():
    rows = DailyDepartmentStats.query.order_by(DailyDepartmentStats.statDate).all()
    by_date = defaultdict(lambda: [0, 0])
    for row in rows:
        by_date[row.statDate][0] += row.occupiedBeds or 0
        by_date[row.statDate][1] += row.totalBeds or 0
    labels = sorted(by_date)
    return {
        "labels": [d.strftime("%b %d") for d in labels],
        "values": [round(100.0 * by_date[d][0] / by_date[d][1], 1) if by_date[d][1] else 0 for d in labels],
    }


@bp.route("/")
def index():
    disease = _disease_frequency()
    effectiveness = _treatment_effectiveness()
    kpis = _department_kpis()
    busiest = _busiest_departments()
    drugs = _drug_consumption()
    alert_freq = _alert_frequency()
    occupancy = _occupancy_history()
    snapshot = (
        DailyDepartmentStats.query.filter(DailyDepartmentStats.statDate == date.today())
        .order_by(DailyDepartmentStats.departmentID)
        .all()
    )

    charts = {
        "disease": {
            "type": "bar", "horizontal": True,
            "labels": [f"{r['code']} · {r['name'][:32]}" for r in disease],
            "datasets": [{"label": "Diagnoses", "data": [r["count"] for r in disease], "tone": "cyan"}],
        },
        "effectiveness": {
            "type": "bar", "stacked": True, "horizontal": True,
            "labels": [r["disease"][:34] for r in effectiveness],
            "datasets": [
                {"label": status, "data": [r["statuses"].get(status, 0) for r in effectiveness], "tone": OUTCOME_TONES[status]}
                for status in OUTCOME_ORDER
                if any(r["statuses"].get(status) for r in effectiveness)
            ],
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
        "drugs": {
            "type": "bar",
            "labels": [r["drug"] for r in drugs],
            "datasets": [{"label": "Units dispensed", "data": [r["totalQuantityDispensed"] for r in drugs], "tone": "good"}],
        },
        "alerts": {
            "type": "doughnut",
            "labels": [name for name, _ in alert_freq],
            "datasets": [{"label": "Alerts", "data": [count for _, count in alert_freq],
                          "tones": ["critical", "warn", "violet", "cyan", "info", "good", "muted"]}],
        },
        "stay": {
            "type": "bar",
            "labels": [r["department"] for r in kpis],
            "datasets": [
                {"label": "Avg stay (days)", "data": [r["avgLengthOfStayDays"] or 0 for r in kpis], "tone": "violet"},
                {"label": "Avg wait (min)", "data": [r["avgWaitMinutes"] or 0 for r in kpis], "tone": "cyan"},
            ],
        },
        "occupancy": {
            "type": "line",
            "labels": occupancy["labels"],
            "datasets": [{"label": "Hospital occupancy %", "data": occupancy["values"], "tone": "critical", "fill": True}],
        },
    }
    return render_template(
        "reports/index.html",
        disease_frequency=disease,
        treatment_effectiveness=effectiveness,
        department_kpis=kpis,
        busiest_departments=busiest,
        drug_consumption=drugs,
        lab_turnaround=_lab_turnaround(),
        daily_snapshot=snapshot,
        charts=charts,
        outcome_order=OUTCOME_ORDER,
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
