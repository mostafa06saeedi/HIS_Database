"""
Module 5 - Lab & Imaging
Mirrors: Labimagingrequest, isCritical, labresult, labalert

isCritical keeps its original name - labresult.status tracks workflow
('Pending'/'Completed'), while clinical severity lives on labalert.severity
('Normal'/'Moderate'/'Critical'), auto-populated by trg_labresult_critical_alert.
"""
from app.extensions import db


class IsCritical(db.Model):
    __tablename__ = "isCritical"

    id = db.Column(db.Integer, primary_key=True)
    type = db.Column(db.String(255))
    referenceMin = db.Column(db.Float)
    referenceMax = db.Column(db.Float)
    isCritical_status = db.Column(db.String(255))
    unit = db.Column(db.String(255))

    @property
    def range_label(self):
        if self.referenceMin is None and self.referenceMax is None:
            return "qualitative"
        if self.referenceMin is None:
            text = f"up to {self.referenceMax:g}"
        elif self.referenceMax is None:
            text = f"{self.referenceMin:g} or more"
        else:
            text = f"{self.referenceMin:g}-{self.referenceMax:g}"
        return f"{text} {self.unit or ''}".strip()


class LabImagingRequest(db.Model):
    __tablename__ = "Labimagingrequest"

    id = db.Column(db.Integer, primary_key=True)
    employeeID = db.Column(db.Integer, db.ForeignKey("employee.id"))
    appointmentID = db.Column(db.Integer, db.ForeignKey("appointment.id"))
    admissionID = db.Column(db.Integer, db.ForeignKey("admission.id"))
    type = db.Column(db.String(255))          # 'Lab' | 'Imaging'
    date = db.Column(db.Date)
    status = db.Column(db.String(255))        # 'Requested' | 'InProgress' | 'Completed'

    employee = db.relationship("Employee")
    appointment = db.relationship("Appointment")
    admission = db.relationship("Admission")
    results = db.relationship("LabResult", back_populates="request")

    @property
    def patient(self):
        if self.appointment and self.appointment.patient:
            return self.appointment.patient
        if self.admission and self.admission.patient:
            return self.admission.patient
        return None


class LabResult(db.Model):
    __tablename__ = "labresult"
    __table_args__ = {"implicit_returning": False}  # trg_labresult_critical_alert

    id = db.Column(db.Integer, primary_key=True)
    reportedbyemployeeID = db.Column(db.Integer, db.ForeignKey("employee.id"))
    isCritical = db.Column(db.Integer, db.ForeignKey("isCritical.id"))
    LabimagingrequestID = db.Column(
        db.Integer, db.ForeignKey("Labimagingrequest.id")
    )
    value = db.Column(db.String(255))
    status = db.Column(db.String(255))   # 'Pending' | 'Completed' - workflow, not severity
    date = db.Column(db.Date)
    description = db.Column(db.String(255))

    reported_by = db.relationship("Employee")
    reference_range = db.relationship("IsCritical")
    request = db.relationship("LabImagingRequest", back_populates="results")
    alerts = db.relationship("LabAlert", back_populates="lab_result")

    @property
    def numeric_value(self):
        try:
            return float(self.value)
        except (TypeError, ValueError):
            return None

    @property
    def flag(self):
        """'low' / 'high' / 'normal' / None - the same comparison the trigger makes."""
        number = self.numeric_value
        ref = self.reference_range
        if number is None or ref is None:
            return None
        if ref.referenceMin is not None and number < ref.referenceMin:
            return "low"
        if ref.referenceMax is not None and number > ref.referenceMax:
            return "high"
        return "normal"


class LabAlert(db.Model):
    __tablename__ = "labalert"

    id = db.Column(db.Integer, primary_key=True)
    doctorID = db.Column(db.Integer, db.ForeignKey("doctor.employeeID"))
    labResultID = db.Column(db.Integer, db.ForeignKey("labresult.id"))
    severity = db.Column(db.String(255))   # 'Normal' | 'Moderate' | 'Critical'
    status = db.Column(db.String(255))     # 'Unreviewed' | 'ConfirmedByNurse' | 'Resolved'
    createdAt = db.Column(db.Date)
    resolvedAt = db.Column(db.Date)

    doctor = db.relationship("Doctor")
    lab_result = db.relationship("LabResult", back_populates="alerts")
