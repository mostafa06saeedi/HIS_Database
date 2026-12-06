"""Module 9 — IoT devices, live readings, smart alerts and thresholds."""
from collections import defaultdict
from datetime import date

from flask import flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from wtforms import DateField, FloatField, SelectField, StringField
from wtforms.validators import DataRequired, Length, Optional

from app.blueprints.common import (
    active_admission_choices,
    department_choices,
    flash_form_errors,
    patient_choices,
    redirect_back,
)
from app.blueprints.iot import bp
from app.extensions import db
from app.models import Alert, AlertThreshold, DeviceTransfer, Employee, IoTDevice, Log
from app.services import ops

MEASUREMENTS = [
    ("HeartRate", "Heart rate", "bpm"),
    ("SpO2", "SpO₂", "%"),
    ("SystolicBP", "Systolic BP", "mmHg"),
    ("DiastolicBP", "Diastolic BP", "mmHg"),
    ("Temperature", "Temperature", "C"),
    ("RespiratoryRate", "Respiratory rate", "/min"),
    ("GlucoseLevel", "Glucose", "mg/dL"),
]
UNITS = {key: unit for key, _, unit in MEASUREMENTS}


class DeviceForm(FlaskForm):
    type = StringField("Device type", validators=[DataRequired(), Length(max=255)])
    macaddress = StringField("MAC address", validators=[Optional(), Length(max=255)])
    status = SelectField("Status", choices=[("Active", "Active"), ("Inactive", "Inactive"), ("UnderMaintenance", "Under maintenance")])
    installationdate = DateField("Installed on", validators=[Optional()])


class AssignForm(FlaskForm):
    patientID = SelectField("Patient", validators=[Optional()])
    departmentID = SelectField("Department", coerce=int, validators=[Optional()])


class ReadingForm(FlaskForm):
    type = SelectField("Measurement", choices=[(k, label) for k, label, _ in MEASUREMENTS])
    value = FloatField("Value", validators=[DataRequired()])
    unit = StringField("Unit", validators=[Optional(), Length(max=255)])


class ThresholdForm(FlaskForm):
    measurementType = SelectField("Measurement", choices=[(k, label) for k, label, _ in MEASUREMENTS])
    minValue = FloatField("Minimum", validators=[Optional()])
    maxValue = FloatField("Maximum", validators=[Optional()])
    severity = SelectField("Severity", choices=[("Critical", "Critical"), ("Moderate", "Moderate"), ("Normal", "Normal")])
    patientID = SelectField("Patient-specific override (optional)", validators=[Optional()])


@bp.route("/")
def devices():
    status = request.args.get("status", "")
    kind = request.args.get("type", "")
    query = IoTDevice.query
    if status:
        query = query.filter(IoTDevice.status == status)
    if kind:
        query = query.filter(IoTDevice.type == kind)
    rows = query.order_by(IoTDevice.id).all()
    latest = {}
    for entry in Log.query.order_by(Log.timestamp.desc()).limit(600):
        latest.setdefault(entry.deviceID, entry)
    types = [t for (t,) in db.session.query(IoTDevice.type).distinct().order_by(IoTDevice.type)]
    counts = dict(db.session.query(IoTDevice.status, db.func.count(IoTDevice.id)).group_by(IoTDevice.status).all())
    return render_template(
        "iot/devices.html",
        devices=rows,
        latest=latest,
        status=status,
        kind=kind,
        types=types,
        counts=counts,
        assigned=DeviceTransfer.query.filter(DeviceTransfer.unassignedAt.is_(None)).count(),
    )


@bp.route("/devices/new", methods=["GET", "POST"])
def new_device():
    form = DeviceForm()
    if request.method == "GET":
        form.installationdate.data = date.today()
    if form.validate_on_submit():
        try:
            device = ops.register_device(
                form.macaddress.data.strip() if form.macaddress.data else None,
                form.type.data.strip(),
                form.status.data,
                form.installationdate.data,
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Device #{device.id} registered.", "success")
            return redirect(url_for("iot.device_detail", device_id=device.id))
    return render_template("iot/device_form.html", form=form)


@bp.route("/devices/<int:device_id>")
def device_detail(device_id):
    device = db.get_or_404(IoTDevice, device_id)
    logs = (
        Log.query.filter_by(deviceID=device.id)
        .order_by(Log.timestamp.desc())
        .limit(120)
        .all()
    )
    series = defaultdict(list)
    for entry in reversed(logs):
        series[entry.type].append(entry)
    charts = {}
    for kind, entries in series.items():
        threshold = AlertThreshold.query.filter_by(measurementType=kind, isGlobal=True).first()
        charts[kind] = {
            "type": "line",
            "labels": [e.timestamp.strftime("%d %b %H:%M") if e.timestamp else "" for e in entries],
            "datasets": [{"label": kind, "data": [e.value for e in entries], "tone": "cyan", "fill": True}],
            "band": [threshold.minValue, threshold.maxValue] if threshold else None,
            "zero": False,
        }
    transfers = (
        DeviceTransfer.query.filter_by(iotdeviceID=device.id)
        .order_by(DeviceTransfer.assignedAt.desc(), DeviceTransfer.id.desc())
        .all()
    )
    assign_form = AssignForm(prefix="assign")
    assign_form.patientID.choices = patient_choices(blank="— no patient —")
    assign_form.departmentID.choices = department_choices(blank="— no department —")
    reading_form = ReadingForm(prefix="reading")
    return render_template(
        "iot/device_detail.html",
        device=device,
        logs=logs[:40],
        charts=charts,
        transfers=transfers,
        assignment=device.current_assignment,
        assign_form=assign_form,
        reading_form=reading_form,
        units=UNITS,
    )


@bp.route("/devices/<int:device_id>/assign", methods=["POST"])
def assign(device_id):
    device = db.get_or_404(IoTDevice, device_id)
    form = AssignForm(prefix="assign")
    form.patientID.choices = patient_choices(blank="—")
    form.departmentID.choices = department_choices(blank="—")
    if form.validate_on_submit():
        try:
            ops.assign_device(device, patient_id=form.patientID.data or None, department_id=form.departmentID.data or None)
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Device #{device.id} assigned.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("iot.device_detail", device_id=device_id))


@bp.route("/devices/<int:device_id>/unassign", methods=["POST"])
def unassign(device_id):
    device = db.get_or_404(IoTDevice, device_id)
    ops.unassign_device(device)
    flash(f"Device #{device.id} unassigned.", "success")
    return redirect(url_for("iot.device_detail", device_id=device_id))


@bp.route("/devices/<int:device_id>/status", methods=["POST"])
def set_status(device_id):
    device = db.get_or_404(IoTDevice, device_id)
    try:
        ops.set_device_status(device, request.form.get("status"))
    except ops.OperationError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Device #{device.id} is now {device.status}.", "success")
    return redirect(url_for("iot.device_detail", device_id=device_id))


@bp.route("/devices/<int:device_id>/readings", methods=["POST"])
def add_reading(device_id):
    """sp_RecordDeviceLog — trg_iotlog_alert compares it against thresholds."""
    device = db.get_or_404(IoTDevice, device_id)
    form = ReadingForm(prefix="reading")
    if form.validate_on_submit():
        try:
            entry, alert = ops.record_device_log(
                device, form.type.data, form.value.data, form.unit.data or UNITS.get(form.type.data)
            )
        except ops.OperationError as exc:
            flash(str(exc), "error")
        else:
            if alert is not None:
                flash(f"{entry.type} {entry.value:g} is out of range — {alert.severity} alert raised.", "warning")
            else:
                flash(f"Reading logged: {entry.type} {entry.value:g} {entry.unit or ''}.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("iot.device_detail", device_id=device_id))


@bp.route("/alerts")
def alerts():
    status_filter = request.args.get("status", "open")
    severity = request.args.get("severity", "")
    query = Alert.query
    if status_filter == "open":
        query = query.filter(Alert.status != "Resolved")
    if severity:
        query = query.filter(Alert.severity == severity)
    alert_rows = query.order_by(Alert.createdtime.desc()).limit(200).all()
    employees = Employee.query.order_by(Employee.name).all()
    counts = dict(
        db.session.query(Alert.status, db.func.count(Alert.id)).group_by(Alert.status).all()
    )
    return render_template(
        "iot/alerts.html",
        alerts=alert_rows,
        status_filter=status_filter,
        severity=severity,
        employees=employees,
        counts=counts,
    )


@bp.route("/alerts/<int:alert_id>/acknowledge", methods=["POST"])
def acknowledge_alert(alert_id):
    """sp_AcknowledgeAlert — 'Unreviewed' -> 'ConfirmedByNurse'."""
    alert = db.get_or_404(Alert, alert_id)
    employee_id = request.form.get("employeeID", type=int) or (g.user.employee_id if g.user else None)
    try:
        ops.acknowledge_alert(alert, employee_id)
    except ops.OperationError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Alert #{alert.id} acknowledged.", "success")
    return redirect_back("iot.alerts")


@bp.route("/alerts/<int:alert_id>/resolve", methods=["POST"])
def resolve_alert(alert_id):
    """sp_ResolveAlert."""
    alert = db.get_or_404(Alert, alert_id)
    ops.resolve_alert(alert, g.user.employee_id if g.user else None)
    flash(f"Alert #{alert.id} marked resolved.", "success")
    return redirect_back("iot.alerts")


@bp.route("/thresholds", methods=["GET", "POST"])
def thresholds():
    form = ThresholdForm()
    form.patientID.choices = patient_choices(blank="— hospital-wide (global) —")
    if form.validate_on_submit():
        if g.user.role not in ("Manager", "Doctor"):
            flash("Only doctors and managers can change alert thresholds.", "error")
        else:
            try:
                ops.create_threshold(
                    form.measurementType.data,
                    form.minValue.data,
                    form.maxValue.data,
                    form.severity.data,
                    patient_id=form.patientID.data or None,
                    employee_id=g.user.employee_id,
                )
            except ops.OperationError as exc:
                flash(str(exc), "error")
            else:
                flash("Threshold saved — new readings are checked against it immediately.", "success")
                return redirect(url_for("iot.thresholds"))
    elif request.method == "POST":
        flash_form_errors(form)
    rows = AlertThreshold.query.order_by(AlertThreshold.isGlobal.desc(), AlertThreshold.measurementType).all()
    return render_template("iot/thresholds.html", thresholds=rows, form=form)


@bp.route("/thresholds/<int:threshold_id>/delete", methods=["POST"])
def delete_threshold(threshold_id):
    threshold = db.get_or_404(AlertThreshold, threshold_id)
    if g.user.role not in ("Manager", "Doctor"):
        flash("Only doctors and managers can change alert thresholds.", "error")
        return redirect(url_for("iot.thresholds"))
    try:
        ops.delete_threshold(threshold)
    except ops.OperationError as exc:
        flash(str(exc), "error")
    else:
        flash("Threshold removed.", "success")
    return redirect(url_for("iot.thresholds"))
