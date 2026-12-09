"""Devices, their readings, vital-sign alerts and alert thresholds."""
from collections import defaultdict
from datetime import date

from flask import flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from sqlalchemy.orm import joinedload, selectinload
from wtforms import DateField, FloatField, SelectField, StringField
from wtforms.validators import DataRequired, Length, Optional

from app.blueprints.common import (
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
    ("SpO2", "SpO2", "%"),
    ("SystolicBP", "Systolic BP", "mmHg"),
    ("DiastolicBP", "Diastolic BP", "mmHg"),
    ("Temperature", "Temperature", "C"),
    ("RespiratoryRate", "Respiratory rate", "/min"),
    ("GlucoseLevel", "Glucose", "mg/dL"),
]
UNITS = {key: unit for key, _, unit in MEASUREMENTS}
LABELS = {key: label for key, label, _ in MEASUREMENTS}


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
    patientID = SelectField("Only for this patient (optional)", validators=[Optional()])


@bp.route("/")
def devices():
    status = request.args.get("status", "")
    kind = request.args.get("type", "")
    query = IoTDevice.query.options(
        selectinload(IoTDevice.transfers).options(
            joinedload(DeviceTransfer.patient), joinedload(DeviceTransfer.department)
        )
    )
    if status:
        query = query.filter(IoTDevice.status == status)
    if kind:
        query = query.filter(IoTDevice.type == kind)
    rows = query.order_by(IoTDevice.id).all()

    # newest reading per device
    newest = (
        db.session.query(Log.deviceID, db.func.max(Log.timestamp).label("ts"))
        .group_by(Log.deviceID)
        .subquery()
    )
    latest = {}
    for entry in Log.query.join(
        newest, db.and_(Log.deviceID == newest.c.deviceID, Log.timestamp == newest.c.ts)
    ):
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
        Log.query.options(selectinload(Log.alerts))
        .filter_by(deviceID=device.id)
        .order_by(Log.timestamp.desc())
        .limit(120)
        .all()
    )
    series = defaultdict(list)
    for entry in reversed(logs):
        series[entry.type].append(entry)
    global_limits = {t.measurementType: t for t in AlertThreshold.query.filter_by(isGlobal=True)}
    charts = {}
    for kind, entries in series.items():
        datasets = [{"label": LABELS.get(kind, kind), "data": [e.value for e in entries], "tone": "cyan"}]
        limits = None
        threshold = global_limits.get(kind)
        if threshold:
            for label, value in (("Min", threshold.minValue), ("Max", threshold.maxValue)):
                if value is not None:
                    datasets.append({"label": label, "data": [value] * len(entries), "tone": "critical", "dashed": True})
            limits = f"{threshold.minValue:g} to {threshold.maxValue:g}" if (
                threshold.minValue is not None and threshold.maxValue is not None
            ) else None
        charts[kind] = {
            "type": "line",
            "labels": [e.timestamp.strftime("%d %b %H:%M") if e.timestamp else "" for e in entries],
            "datasets": datasets,
            "limits": limits,
            "zero": False,
        }
    transfers = (
        DeviceTransfer.query.filter_by(iotdeviceID=device.id)
        .order_by(DeviceTransfer.assignedAt.desc(), DeviceTransfer.id.desc())
        .all()
    )
    assign_form = AssignForm(prefix="assign")
    assign_form.patientID.choices = patient_choices(blank="No patient")
    assign_form.departmentID.choices = department_choices(blank="No department")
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
    form.patientID.choices = patient_choices(blank="-")
    form.departmentID.choices = department_choices(blank="-")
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
    """sp_RecordDeviceLog - trg_iotlog_alert compares it against thresholds."""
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
                flash(f"{entry.type} {entry.value:g} is out of range ({alert.severity} alert created).", "warning")
            else:
                flash(f"Reading logged: {entry.type} {entry.value:g} {entry.unit or ''}.", "success")
    else:
        flash_form_errors(form)
    return redirect(url_for("iot.device_detail", device_id=device_id))


@bp.route("/alerts")
def alerts():
    status_filter = request.args.get("status", "open")
    severity = request.args.get("severity", "")
    query = Alert.query.options(
        joinedload(Alert.threshold),
        joinedload(Alert.acknowledged_by),
        joinedload(Alert.log).joinedload(Log.device).selectinload(IoTDevice.transfers).options(
            joinedload(DeviceTransfer.patient), joinedload(DeviceTransfer.department)
        ),
    )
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
    """sp_AcknowledgeAlert - 'Unreviewed' -> 'ConfirmedByNurse'."""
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
    form.patientID.choices = patient_choices(blank="All patients (global)")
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
                flash("Threshold saved.", "success")
                return redirect(url_for("iot.thresholds"))
    elif request.method == "POST":
        flash_form_errors(form)
    rows = (
        AlertThreshold.query.options(joinedload(AlertThreshold.patient), joinedload(AlertThreshold.employee))
        .order_by(AlertThreshold.isGlobal.desc(), AlertThreshold.measurementType)
        .all()
    )
    alert_counts = dict(
        db.session.query(Alert.alertThresholdID, db.func.count(Alert.id)).group_by(Alert.alertThresholdID).all()
    )
    return render_template("iot/thresholds.html", thresholds=rows, form=form, alert_counts=alert_counts)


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
