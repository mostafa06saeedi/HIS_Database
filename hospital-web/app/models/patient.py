"""
Module 1 — Patient Management
Mirrors: patient, medicalrecord, insurance, icddisease, doctordiagnosis
"""
from datetime import date

from app.extensions import db


class Insurance(db.Model):
    __tablename__ = "insurance"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255))
    type = db.Column(db.String(255))
    coveragepercent = db.Column(db.Float)
    isActive = db.Column(db.Boolean)

    patients = db.relationship("Patient", back_populates="insurance")


class Patient(db.Model):
    __tablename__ = "patient"

    nationalID = db.Column(db.String(255), primary_key=True)
    insuranceID = db.Column(db.Integer, db.ForeignKey("insurance.id"))
    name = db.Column(db.String(255))
    datebirth = db.Column(db.Date)
    gender = db.Column(db.String(255))  # CK_patient_gender: Male | Female
    phone = db.Column(db.String(255))
    address = db.Column(db.String(255))

    insurance = db.relationship("Insurance", back_populates="patients")
    medical_record = db.relationship(
        "MedicalRecord", back_populates="patient", uselist=False
    )
    appointments = db.relationship("Appointment", back_populates="patient")
    admissions = db.relationship("Admission", back_populates="patient")

    # Phase 2 (§5 — clinical decision support)
    allergies = db.relationship("PatientAllergy", back_populates="patient")
    # Phase 2 (§2 — patient follow-up / treatment tracking)
    followups = db.relationship("FollowUp", back_populates="patient")

    @property
    def age(self):
        """Mirrors fn_CalculateAge."""
        if not self.datebirth:
            return None
        today = date.today()
        return today.year - self.datebirth.year - (
            (today.month, today.day) < (self.datebirth.month, self.datebirth.day)
        )

    @property
    def active_admission(self):
        """Mirrors fn_GetPatientActiveAdmission."""
        active = [a for a in self.admissions if a.exitdate is None]
        return max(active, key=lambda a: a.entrydate or date.min) if active else None


class MedicalRecord(db.Model):
    __tablename__ = "medicalrecord"

    id = db.Column(db.Integer, primary_key=True)
    patientID = db.Column(
        db.String(255), db.ForeignKey("patient.nationalID"), unique=True
    )
    preMedicalRecord = db.Column(db.String(255))
    predrugconsumption = db.Column(db.String(255))
    weight = db.Column(db.Float)
    height = db.Column(db.Float)
    bloodpressure = db.Column(db.String(255))
    smokingHistory = db.Column(db.String(255))

    patient = db.relationship("Patient", back_populates="medical_record")

    @property
    def bmi(self):
        if not self.weight or not self.height:
            return None
        meters = self.height / 100.0
        return round(self.weight / (meters * meters), 1)

    @property
    def bmi_band(self):
        value = self.bmi
        if value is None:
            return None
        if value < 18.5:
            return "Underweight"
        if value < 25:
            return "Normal"
        if value < 30:
            return "Overweight"
        return "Obese"


class ICDDisease(db.Model):
    __tablename__ = "icddisease"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(255))
    name = db.Column(db.String(255))


class DoctorDiagnosis(db.Model):
    __tablename__ = "doctordiagnosis"

    id = db.Column(db.Integer, primary_key=True)
    appointmentID = db.Column(db.Integer, db.ForeignKey("appointment.id"))
    admissionID = db.Column(db.Integer, db.ForeignKey("admission.id"))
    icdID = db.Column(db.Integer, db.ForeignKey("icddisease.id"))
    description = db.Column(db.String(255))

    icd = db.relationship("ICDDisease")
    appointment = db.relationship("Appointment", back_populates="diagnoses")
    admission = db.relationship("Admission", back_populates="diagnoses")

    # Phase 2 (§1 — treatment outcome is evaluated per diagnosed condition)
    outcomes = db.relationship("TreatmentOutcome", back_populates="diagnosis")
    followups = db.relationship("FollowUp", back_populates="diagnosis")

    @property
    def encounter_date(self):
        if self.appointment and self.appointment.date:
            return self.appointment.date
        if self.admission and self.admission.entrydate:
            return self.admission.entrydate
        return None

    @property
    def label(self):
        if self.icd:
            return f"{self.icd.code} · {self.icd.name}"
        return f"Diagnosis #{self.id}"
