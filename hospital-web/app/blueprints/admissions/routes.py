"""Admissions, transfers, discharges and the bed board."""
from datetime import date

from flask import flash, redirect, render_template, request, url_for
from sqlalchemy.orm import joinedload

from app.blueprints.admissions import bp
from app.blueprints.admissions.forms import AdmissionForm, DischargeForm, TransferForm
from app.blueprints.common import (
    doctor_choices,
    flash_form_errors,
    free_bed_choices,
    page_arg,
    page_size,
    patient_choices,
)
from app.extensions import db
from app.models import Admission, Bed, Department, Patient, PatientTransfer
from app.services import analytics, ops


@bp.route("/")
def index():
    show = request.args.get("show", "active")
    department_id = request.args.get("department", type=int)
    term = request.args.get("q", "").strip()

    query = Admission.query.options(
        joinedload(Admission.patient),
        joinedload(Admission.employee),
        joinedload(Admission.bed).joinedload(Bed.department),
    )
    if show == "active":
        query = query.filter(Admission.exitdate.is_(None))
    elif show == "discharged":
        query = query.filter(Admission.exitdate.isnot(None))
    if department_id:
        query = query.join(Bed, Admission.bedID == Bed.id).filter(Bed.departmentID == department_id)
    if term:
        query = query.join(Patient, Admission.patientID == Patient.nationalID).filter(
            db.or_(Patient.name.ilike(f"%{term}%"), Patient.nationalID.ilike(f"%{term}%"))
        )
    pagination = query.order_by(Admission.entrydate.desc(), Admission.id.desc()).paginate(
        page=page_arg(), per_page=page_size(), error_out=False
    )
    return render_template(
        "admissions/list.html",
        pagination=pagination,
        admissions=pagination.items,
        show=show,
        department_id=department_id,
        term=term,
        departments=Department.query.order_by(Department.name).all(),
        beds=analytics.bed_summary(),
        active_count=Admission.query.filter(Admission.exitdate.is_(None)).count(),
    )


@bp.route("/beds")
def beds():
    return render_template(
        "admissions/beds.html",
        board=analytics.bed_board(),
        beds=analytics.bed_summary(),
    )


@bp.route("/new", methods=["GET", "POST"])
def create():
    form = AdmissionForm()
    form.patientID.choices = patient_choices(blank="Select a patient")
    form.bedID.choices = free_bed_choices()
    form.employeeID.choices = doctor_choices(blank="Not assigned")
    if request.method == "GET":
        form.entrydate.data = date.today()
        if request.args.get("patient"):
            form.patientID.data = request.args["patient"]
        if request.args.get("bed", type=int):
            form.bedID.data = request.args.get("bed", type=int)

    if not form.bedID.choices:
        flash("No free beds are available right now.", "error")

    if form.validate_on_submit():
        try:
            admission = ops.admit_patient(
                patient_id=form.patientID.data,
                bed_id=form.bedID.data,
                employee_id=form.employeeID.data or None,
                entrydate=form.entrydate.data,
                reason=form.reason.data,
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash("Patient admitted.", "success")
            return redirect(url_for("admissions.detail", admission_id=admission.id))
    return render_template("admissions/form.html", form=form)


@bp.route("/<int:admission_id>")
def detail(admission_id):
    admission = db.get_or_404(Admission, admission_id)
    discharge_form = DischargeForm()
    discharge_form.exitdate.data = date.today()
    transfer_form = TransferForm()
    transfer_form.toBedID.choices = free_bed_choices()
    transfers = (
        PatientTransfer.query.filter_by(admissionID=admission.id)
        .order_by(PatientTransfer.date.desc(), PatientTransfer.id.desc())
        .all()
    )
    return render_template(
        "admissions/detail.html",
        admission=admission,
        discharge_form=discharge_form,
        transfer_form=transfer_form,
        transfers=transfers,
    )


@bp.route("/<int:admission_id>/discharge", methods=["POST"])
def discharge(admission_id):
    admission = db.get_or_404(Admission, admission_id)
    form = DischargeForm()
    if form.validate_on_submit():
        try:
            ops.discharge_patient(admission, form.exitdate.data)
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash("Patient discharged and the bed is free again.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("admissions.detail", admission_id=admission_id))


@bp.route("/<int:admission_id>/transfer", methods=["POST"])
def transfer(admission_id):
    admission = db.get_or_404(Admission, admission_id)
    form = TransferForm()
    form.toBedID.choices = free_bed_choices()
    if form.validate_on_submit():
        try:
            record = ops.transfer_patient(admission, form.toBedID.data, form.reason.data)
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Patient transferred to bed {record.toBedID}.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("admissions.detail", admission_id=admission_id))
