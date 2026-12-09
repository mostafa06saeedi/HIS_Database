"""Patients: list, registration, the patient page and its clinical forms."""
from collections import defaultdict
from datetime import date, datetime

from flask import abort, flash, redirect, render_template, request, url_for
from sqlalchemy.orm import joinedload, selectinload

from app.blueprints.common import (
    doctor_choices,
    drug_choices,
    encounter_choices,
    flash_form_errors,
    icd_choices,
    page_arg,
    page_size,
    split_encounter,
)
from app.blueprints.patients import bp
from app.blueprints.patients.forms import (
    DiagnosisForm,
    FollowUpForm,
    MedicalRecordForm,
    PatientAllergyForm,
    PatientForm,
    TreatmentOutcomeForm,
)
from app.extensions import db
from app.models import (
    Admission,
    Appointment,
    DeviceTransfer,
    DoctorDiagnosis,
    FollowUp,
    Insurance,
    Invoice,
    LabImagingRequest,
    LabResult,
    Log,
    MedicalRecord,
    Patient,
    PatientAllergy,
    Prescription,
    PrescriptionItem,
    SurgeryRecord,
    TreatmentOutcome,
)


VITAL_LABELS = {
    "HeartRate": "Heart rate", "SpO2": "SpO2", "SystolicBP": "Systolic BP", "DiastolicBP": "Diastolic BP",
    "Temperature": "Temperature", "RespiratoryRate": "Respiratory rate", "GlucoseLevel": "Glucose",
}


def _insurance_choices():
    return [(0, "None")] + [
        (i.id, f"{i.name} ({i.coveragepercent:g}%)" if i.coveragepercent is not None else i.name)
        for i in Insurance.query.order_by(Insurance.name).all()
    ]


def _diagnoses_for(patient):
    """ICD diagnoses reach a patient through an appointment or an admission."""
    return (
        DoctorDiagnosis.query.outerjoin(Appointment, DoctorDiagnosis.appointmentID == Appointment.id)
        .outerjoin(Admission, DoctorDiagnosis.admissionID == Admission.id)
        .filter(
            db.or_(
                Appointment.patientID == patient.nationalID,
                Admission.patientID == patient.nationalID,
            )
        )
        .order_by(DoctorDiagnosis.id.desc())
        .all()
    )


def _lab_requests_for(patient):
    return (
        LabImagingRequest.query.options(
            selectinload(LabImagingRequest.results).joinedload(LabResult.reference_range)
        )
        .outerjoin(Appointment, LabImagingRequest.appointmentID == Appointment.id)
        .outerjoin(Admission, LabImagingRequest.admissionID == Admission.id)
        .filter(
            db.or_(
                Appointment.patientID == patient.nationalID,
                Admission.patientID == patient.nationalID,
            )
        )
        .order_by(LabImagingRequest.date.desc(), LabImagingRequest.id.desc())
        .all()
    )


def _vitals_for(patient):
    device_ids = [
        t.iotdeviceID for t in DeviceTransfer.query.filter_by(patientID=patient.nationalID).all()
    ]
    if not device_ids:
        return [], {}
    logs = (
        Log.query.filter(Log.deviceID.in_(device_ids))
        .order_by(Log.timestamp.desc())
        .limit(120)
        .all()
    )
    latest = {}
    series = defaultdict(list)
    for entry in logs:
        latest.setdefault(entry.type, entry)
        series[entry.type].append(entry)
    charts = {}
    for kind, entries in series.items():
        entries = list(reversed(entries))[-24:]
        charts[kind] = {
            "type": "line",
            "labels": [e.timestamp.strftime("%d %b %H:%M") if e.timestamp else "" for e in entries],
            "datasets": [{"label": VITAL_LABELS.get(kind, kind), "data": [e.value for e in entries], "tone": "cyan"}],
            "zero": False,
        }
    return list(latest.values()), charts


def _timeline(patient, diagnoses, prescriptions, lab_requests, followups):
    events = []
    for a in patient.appointments:
        if a.date:
            events.append({
                "when": datetime.combine(a.date, a.time or datetime.min.time()),
                "icon": "calendar", "tone": a.status,
                "title": f"Appointment, {a.department.name}" if a.department else "Appointment",
                "meta": ", ".join(x for x in [a.employee.name if a.employee else "", "online" if a.appointment_type == "Online" else "in person"] if x),
                "status": a.status,
            })
    for adm in patient.admissions:
        if adm.entrydate:
            events.append({
                "when": datetime.combine(adm.entrydate, datetime.min.time()),
                "icon": "bed", "tone": "occupied",
                "title": f"Admitted to bed {adm.bedID}",
                "meta": adm.reason or "",
                "status": "Active" if adm.is_active else None,
                "url": url_for("admissions.detail", admission_id=adm.id),
            })
        if adm.exitdate:
            events.append({
                "when": datetime.combine(adm.exitdate, datetime.max.time()),
                "icon": "check-circle", "tone": "good",
                "title": "Discharged",
                "meta": f"after {adm.length_of_stay_days} days",
                "url": url_for("admissions.detail", admission_id=adm.id),
            })
    for d in diagnoses:
        when = d.encounter_date
        if when:
            events.append({
                "when": datetime.combine(when, datetime.min.time()),
                "icon": "stethoscope", "tone": "info",
                "title": f"Diagnosis {d.icd.code}" if d.icd else "Diagnosis",
                "meta": d.icd.name if d.icd else (d.description or ""),
            })
    for p in prescriptions:
        if p.date:
            events.append({
                "when": datetime.combine(p.date, datetime.min.time()),
                "icon": "pill", "tone": p.status,
                "title": "Prescription",
                "meta": p.drug_names,
                "status": p.status,
                "url": url_for("pharmacy.detail", prescription_id=p.id),
            })
    for r in lab_requests:
        if r.date:
            events.append({
                "when": datetime.combine(r.date, datetime.min.time()),
                "icon": "flask", "tone": r.status,
                "title": f"{r.type or 'Lab'} request",
                "meta": ", ".join(
                    f"{res.reference_range.type if res.reference_range else 'Result'}: {res.value}" for res in r.results
                ) or "awaiting result",
                "status": r.status,
                "url": url_for("lab.detail", request_id=r.id),
            })
    for f in followups:
        if f.followUpDate:
            events.append({
                "when": datetime.combine(f.followUpDate, datetime.min.time()),
                "icon": "activity", "tone": f.progressStatus,
                "title": "Follow-up",
                "meta": f.newSymptoms or "no new symptoms",
                "status": f.progressStatus,
            })
    for s in SurgeryRecord.query.filter_by(patientID=patient.nationalID).all():
        when = s.actualStart or s.scheduledStart
        if when:
            events.append({
                "when": when, "icon": "scalpel", "tone": s.status,
                "title": s.procedureName or "Surgery",
                "meta": f"Room {s.operating_room.roomNumber}" if s.operating_room else "",
                "status": s.status,
            })
    events.sort(key=lambda e: e["when"], reverse=True)
    return events


@bp.route("/")
def index():
    term = request.args.get("q", "").strip()
    gender = request.args.get("gender", "")
    insurance_id = request.args.get("insurance", type=int)
    status = request.args.get("status", "")

    query = Patient.query.options(joinedload(Patient.insurance))
    if term:
        like = f"%{term}%"
        query = query.filter(
            db.or_(Patient.name.ilike(like), Patient.nationalID.ilike(like), Patient.phone.ilike(like))
        )
    if gender:
        query = query.filter(Patient.gender == gender)
    if insurance_id:
        query = query.filter(Patient.insuranceID == insurance_id)
    active_ids = {
        pid for (pid,) in db.session.query(Admission.patientID).filter(Admission.exitdate.is_(None))
    }
    if status == "inpatient":
        query = query.filter(Patient.nationalID.in_(active_ids or {""}))
    elif status == "outpatient":
        query = query.filter(Patient.nationalID.notin_(active_ids or {""}))

    pagination = query.order_by(Patient.name).paginate(page=page_arg(), per_page=page_size(), error_out=False)
    stats = {
        "total": Patient.query.count(),
        "inpatients": len(active_ids),
    }
    return render_template(
        "patients/list.html",
        pagination=pagination,
        patients=pagination.items,
        active_ids=active_ids,
        term=term,
        gender=gender,
        insurance_id=insurance_id,
        status=status,
        insurances=Insurance.query.order_by(Insurance.name).all(),
        stats=stats,
    )


@bp.route("/new", methods=["GET", "POST"])
def create():
    form = PatientForm()
    form.insuranceID.choices = _insurance_choices()

    if form.validate_on_submit():
        if db.session.get(Patient, form.nationalID.data.strip()):
            flash(f"A patient with national ID {form.nationalID.data} already exists.", "error")
            return render_template("patients/form.html", form=form, patient=None)
        patient = Patient(
            nationalID=form.nationalID.data.strip(),
            name=form.name.data.strip(),
            datebirth=form.datebirth.data,
            gender=form.gender.data or None,
            phone=form.phone.data or None,
            address=form.address.data or None,
            insuranceID=form.insuranceID.data or None,
        )
        db.session.add(patient)
        db.session.commit()
        flash(f"Patient {patient.name} registered.", "success")
        return redirect(url_for("patients.detail", national_id=patient.nationalID))

    return render_template("patients/form.html", form=form, patient=None)


@bp.route("/<national_id>")
def detail(national_id):
    patient = db.session.get(
        Patient,
        national_id,
        options=[
            joinedload(Patient.insurance),
            selectinload(Patient.appointments).options(
                joinedload(Appointment.employee), joinedload(Appointment.department)
            ),
            selectinload(Patient.admissions),
        ],
    )
    if patient is None:
        abort(404)
    diagnoses = _diagnoses_for(patient)
    prescriptions = (
        Prescription.query.options(
            joinedload(Prescription.employee),
            selectinload(Prescription.items).joinedload(PrescriptionItem.drug),
        )
        .filter_by(patientID=patient.nationalID)
        .order_by(Prescription.date.desc(), Prescription.id.desc())
        .all()
    )
    allergies = (
        PatientAllergy.query.filter_by(patientID=patient.nationalID)
        .order_by(PatientAllergy.recordedDate.desc())
        .all()
    )
    followups = (
        FollowUp.query.filter_by(patientID=patient.nationalID)
        .order_by(FollowUp.followUpDate.desc())
        .all()
    )
    lab_requests = _lab_requests_for(patient)
    invoices = (
        Invoice.query.filter_by(patientID=patient.nationalID)
        .order_by(Invoice.date.desc(), Invoice.id.desc())
        .all()
    )
    outcomes_by_diagnosis = {
        d.id: sorted(d.outcomes, key=lambda o: o.evaluatedDate or date.min, reverse=True)
        for d in diagnoses
    }
    vitals, vital_charts = _vitals_for(patient)

    record_form = MedicalRecordForm(obj=patient.medical_record)
    diagnosis_form = DiagnosisForm()
    diagnosis_form.encounter.choices = encounter_choices(patient.nationalID)
    diagnosis_form.icdID.choices = icd_choices()
    allergy_form = PatientAllergyForm()
    allergy_form.drugID.choices = drug_choices(blank="Not in the drug list")
    followup_form = FollowUpForm()
    followup_form.employeeID.choices = doctor_choices()
    followup_form.doctordiagnosisID.choices = [(0, "Not linked to a diagnosis")] + [
        (d.id, d.label) for d in diagnoses
    ]
    followup_form.followUpDate.data = date.today()
    outcome_form = TreatmentOutcomeForm()
    outcome_form.complicationICD_ID.choices = icd_choices(blank="None")
    outcome_form.evaluatedbyemployeeID.choices = doctor_choices(blank="Not specified")

    balance = sum(inv.remaining_balance or 0 for inv in invoices)
    return render_template(
        "patients/detail.html",
        patient=patient,
        record=patient.medical_record,
        diagnoses=diagnoses,
        prescriptions=prescriptions,
        allergies=allergies,
        followups=followups,
        lab_requests=lab_requests,
        invoices=invoices,
        balance=balance,
        outcomes_by_diagnosis=outcomes_by_diagnosis,
        vitals=vitals,
        vital_charts=vital_charts,
        timeline=_timeline(patient, diagnoses, prescriptions, lab_requests, followups),
        appointments=sorted(patient.appointments, key=lambda a: (a.date or date.min), reverse=True),
        admissions=sorted(patient.admissions, key=lambda a: (a.entrydate or date.min), reverse=True),
        record_form=record_form,
        diagnosis_form=diagnosis_form,
        allergy_form=allergy_form,
        followup_form=followup_form,
        outcome_form=outcome_form,
    )


@bp.route("/<national_id>/edit", methods=["GET", "POST"])
def edit(national_id):
    patient = db.get_or_404(Patient, national_id)
    form = PatientForm(obj=patient)
    form.insuranceID.choices = _insurance_choices()

    if form.validate_on_submit():
        patient.name = form.name.data.strip()
        patient.datebirth = form.datebirth.data
        patient.gender = form.gender.data or None
        patient.phone = form.phone.data or None
        patient.address = form.address.data or None
        patient.insuranceID = form.insuranceID.data or None
        db.session.commit()
        flash(f"Patient {patient.name} updated.", "success")
        return redirect(url_for("patients.detail", national_id=patient.nationalID))

    form.nationalID.data = patient.nationalID  # PK - not editable
    return render_template("patients/form.html", form=form, patient=patient)


@bp.route("/<national_id>/medical-record", methods=["POST"])
def save_medical_record(national_id):
    patient = db.get_or_404(Patient, national_id)
    form = MedicalRecordForm()
    if form.validate_on_submit():
        record = patient.medical_record
        if record is None:
            record = MedicalRecord(patientID=patient.nationalID)
            db.session.add(record)
        record.preMedicalRecord = form.preMedicalRecord.data or None
        record.predrugconsumption = form.predrugconsumption.data or None
        record.smokingHistory = form.smokingHistory.data or None
        record.weight = form.weight.data
        record.height = form.height.data
        record.bloodpressure = form.bloodpressure.data or None
        db.session.commit()
        flash("Medical record saved.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("patients.detail", national_id=national_id, _anchor="record"))


@bp.route("/<national_id>/diagnoses", methods=["POST"])
def add_diagnosis(national_id):
    """sp_AddDoctorDiagnosis."""
    patient = db.get_or_404(Patient, national_id)
    form = DiagnosisForm()
    form.encounter.choices = encounter_choices(patient.nationalID)
    form.icdID.choices = icd_choices()
    if form.validate_on_submit():
        appointment_id, admission_id = split_encounter(form.encounter.data)
        if not appointment_id and not admission_id:
            flash("Pick the appointment or admission this diagnosis belongs to.", "error")
        else:
            db.session.add(DoctorDiagnosis(
                appointmentID=appointment_id,
                admissionID=admission_id,
                icdID=form.icdID.data,
                description=form.description.data or None,
            ))
            db.session.commit()
            flash("Diagnosis recorded.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("patients.detail", national_id=national_id, _anchor="clinical"))


@bp.route("/<national_id>/allergies", methods=["POST"])
def add_allergy(national_id):
    """sp_RecordPatientAllergy (§5) - checked live by trg_prescriptionitem_safety_check."""
    patient = db.get_or_404(Patient, national_id)
    form = PatientAllergyForm()
    form.drugID.choices = drug_choices(blank="Not in the drug list")
    if form.validate_on_submit():
        if not form.drugID.data and not form.substanceName.data:
            flash("Give either a catalogued drug or a substance name.", "error")
        else:
            db.session.add(PatientAllergy(
                patientID=patient.nationalID,
                drugID=form.drugID.data or None,
                substanceName=form.substanceName.data or None,
                severity=form.severity.data,
                reaction=form.reaction.data or None,
                recordedDate=date.today(),
            ))
            db.session.commit()
            flash("Allergy recorded.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("patients.detail", national_id=national_id, _anchor="clinical"))


@bp.route("/<national_id>/followups", methods=["POST"])
def add_followup(national_id):
    """sp_AddFollowUp (§2) - a change description is required when the plan changed."""
    patient = db.get_or_404(Patient, national_id)
    form = FollowUpForm()
    form.employeeID.choices = doctor_choices()
    form.doctordiagnosisID.choices = [(0, "-")] + [(d.id, d.label) for d in _diagnoses_for(patient)]
    if form.validate_on_submit():
        if form.treatmentChanged.data and not form.changeDescription.data:
            flash("Describe the change when the treatment plan changed.", "error")
        else:
            db.session.add(FollowUp(
                patientID=patient.nationalID,
                doctordiagnosisID=form.doctordiagnosisID.data or None,
                employeeID=form.employeeID.data,
                followUpDate=form.followUpDate.data,
                newSymptoms=form.newSymptoms.data or None,
                progressStatus=form.progressStatus.data or None,
                treatmentChanged=bool(form.treatmentChanged.data),
                changeDescription=form.changeDescription.data or None,
                nextFollowUpDate=form.nextFollowUpDate.data,
            ))
            db.session.commit()
            flash("Follow-up recorded.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("patients.detail", national_id=national_id, _anchor="followups"))


@bp.route("/<national_id>/diagnoses/<int:diagnosis_id>/outcome", methods=["POST"])
def add_outcome(national_id, diagnosis_id):
    """sp_RecordTreatmentOutcome (§1)."""
    diagnosis = db.get_or_404(DoctorDiagnosis, diagnosis_id)
    form = TreatmentOutcomeForm()
    form.complicationICD_ID.choices = icd_choices(blank="None")
    form.evaluatedbyemployeeID.choices = doctor_choices(blank="Not specified")
    if form.validate_on_submit():
        db.session.add(TreatmentOutcome(
            doctordiagnosisID=diagnosis.id,
            outcomeStatus=form.outcomeStatus.data,
            complicationICD_ID=form.complicationICD_ID.data or None,
            complicationNote=form.complicationNote.data or None,
            evaluatedDate=date.today(),
            evaluatedbyemployeeID=form.evaluatedbyemployeeID.data or None,
        ))
        db.session.commit()
        flash("Treatment outcome recorded.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("patients.detail", national_id=national_id, _anchor="clinical"))
