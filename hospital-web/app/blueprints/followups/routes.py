"""Follow-up visits after treatment."""
from datetime import date, timedelta

from flask import flash, redirect, render_template, request, url_for
from sqlalchemy.orm import joinedload

from app.blueprints.common import doctor_choices, patient_choices
from app.blueprints.followups import bp
from app.blueprints.followups.forms import FollowUpCreateForm
from app.extensions import db
from app.models import DoctorDiagnosis, FollowUp


@bp.route("/")
def index():
    """Mirrors vw_DoctorFollowUpQueue, hospital-wide."""
    scope = request.args.get("scope", "upcoming")
    progress = request.args.get("progress", "")
    today = date.today()
    query = FollowUp.query.options(
        joinedload(FollowUp.patient),
        joinedload(FollowUp.employee),
        joinedload(FollowUp.diagnosis).joinedload(DoctorDiagnosis.icd),
    )
    if scope == "upcoming":
        query = query.filter(FollowUp.nextFollowUpDate.isnot(None), FollowUp.nextFollowUpDate >= today)
    elif scope == "overdue":
        query = query.filter(FollowUp.nextFollowUpDate.isnot(None), FollowUp.nextFollowUpDate < today)
    if progress:
        query = query.filter(FollowUp.progressStatus == progress)
    if scope in ("upcoming", "overdue"):
        query = query.order_by(FollowUp.nextFollowUpDate)
    else:
        query = query.order_by(FollowUp.followUpDate.desc())
    followups = query.all()
    counts = dict(
        db.session.query(FollowUp.progressStatus, db.func.count(FollowUp.id)).group_by(FollowUp.progressStatus).all()
    )
    due_week = FollowUp.query.filter(
        FollowUp.nextFollowUpDate >= today, FollowUp.nextFollowUpDate <= today + timedelta(days=7)
    ).count()
    return render_template(
        "followups/index.html",
        followups=followups,
        scope=scope,
        progress=progress,
        counts=counts,
        due_week=due_week,
        today=today,
    )


@bp.route("/new", methods=["GET", "POST"])
def create():
    form = FollowUpCreateForm()
    form.patientID.choices = patient_choices(blank="Select a patient")
    form.employeeID.choices = doctor_choices()
    form.doctordiagnosisID.choices = [(0, "Not linked to a diagnosis")] + [
        (d.id, d.label)
        for d in DoctorDiagnosis.query.options(joinedload(DoctorDiagnosis.icd))
        .order_by(DoctorDiagnosis.id.desc())
        .limit(300)
        .all()
    ]
    if request.method == "GET":
        form.followUpDate.data = date.today()
        if request.args.get("patientID"):
            form.patientID.data = request.args["patientID"]

    if form.validate_on_submit():
        if form.treatmentChanged.data and not form.changeDescription.data:
            flash("Describe the change when the treatment plan changed.", "error")
            return render_template("followups/form.html", form=form)
        db.session.add(FollowUp(
            patientID=form.patientID.data,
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
        return redirect(url_for("followups.index"))
    return render_template("followups/form.html", form=form)
