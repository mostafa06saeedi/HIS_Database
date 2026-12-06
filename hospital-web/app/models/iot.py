"""
Module 9 — IoT & Smart Alerts
Mirrors: iotdevice, devicetransfer, logs, AlertThreshold, alert
"""
from app.extensions import db


class IoTDevice(db.Model):
    __tablename__ = "iotdevice"

    id = db.Column(db.Integer, primary_key=True)
    macaddress = db.Column(db.String(255))
    type = db.Column(db.String(255))
    status = db.Column(db.String(255))  # Active | Inactive | UnderMaintenance
    installationdate = db.Column(db.Date)

    transfers = db.relationship("DeviceTransfer", back_populates="device")
    logs = db.relationship("Log", back_populates="device")

    @property
    def current_assignment(self):
        open_rows = [t for t in self.transfers if t.unassignedAt is None]
        if not open_rows:
            return None
        return max(open_rows, key=lambda t: (t.assignedAt is not None, t.assignedAt, t.id))


class DeviceTransfer(db.Model):
    __tablename__ = "devicetransfer"
    __table_args__ = {"implicit_returning": False}  # trg_devicetransfer_close_previous

    id = db.Column(db.Integer, primary_key=True)
    patientID = db.Column(db.String(255), db.ForeignKey("patient.nationalID"))
    admissionID = db.Column(db.Integer, db.ForeignKey("admission.id"))
    departmentID = db.Column(db.Integer, db.ForeignKey("department.id"))
    bedID = db.Column(db.Integer, db.ForeignKey("bed.id"))
    iotdeviceID = db.Column(db.Integer, db.ForeignKey("iotdevice.id"))
    assignedAt = db.Column(db.Date)
    unassignedAt = db.Column(db.Date)

    patient = db.relationship("Patient")
    admission = db.relationship("Admission")
    department = db.relationship("Department")
    bed = db.relationship("Bed")
    device = db.relationship("IoTDevice", back_populates="transfers")

    @property
    def is_active(self):
        return self.unassignedAt is None

    @property
    def target_label(self):
        if self.patient:
            return self.patient.name
        if self.bedID:
            return f"Bed {self.bedID}"
        if self.department:
            return self.department.name
        return "—"


class Log(db.Model):
    __tablename__ = "logs"
    __table_args__ = {"implicit_returning": False}  # trg_iotlog_alert

    id = db.Column(db.Integer, primary_key=True)
    deviceID = db.Column(db.Integer, db.ForeignKey("iotdevice.id"))
    timestamp = db.Column(db.DateTime)
    type = db.Column(db.String(255))  # HeartRate, SpO2, Temperature, SystolicBP ...
    value = db.Column(db.Float)
    unit = db.Column(db.String(255))

    device = db.relationship("IoTDevice", back_populates="logs")
    alerts = db.relationship("Alert", back_populates="log")


class AlertThreshold(db.Model):
    __tablename__ = "AlertThreshold"

    id = db.Column(db.Integer, primary_key=True)
    measurementType = db.Column(db.String(255))
    minValue = db.Column(db.Float)
    maxValue = db.Column(db.Float)
    severity = db.Column(db.String(255))  # Normal | Moderate | Critical
    isGlobal = db.Column(db.Boolean)
    employeeID = db.Column(db.Integer, db.ForeignKey("employee.id"))
    patientID = db.Column(db.String(255), db.ForeignKey("patient.nationalID"))
    createdate = db.Column(db.Date)

    employee = db.relationship("Employee")
    patient = db.relationship("Patient")
    alerts = db.relationship("Alert", back_populates="threshold")


class Alert(db.Model):
    __tablename__ = "alert"

    id = db.Column(db.Integer, primary_key=True)
    logID = db.Column(db.Integer, db.ForeignKey("logs.id"))
    alertThresholdID = db.Column(db.Integer, db.ForeignKey("AlertThreshold.id"))
    acknowledgedbyemployeeID = db.Column(db.Integer, db.ForeignKey("employee.id"))
    severity = db.Column(db.String(255))
    status = db.Column(db.String(255))  # Unreviewed | ConfirmedByNurse | Resolved
    createdtime = db.Column(db.DateTime)
    resolvedtime = db.Column(db.DateTime)

    log = db.relationship("Log", back_populates="alerts")
    threshold = db.relationship("AlertThreshold", back_populates="alerts")
    acknowledged_by = db.relationship("Employee")
