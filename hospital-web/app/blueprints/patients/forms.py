from flask_wtf import FlaskForm
from wtforms import (
    BooleanField,
    DateField,
    FloatField,
    SelectField,
    StringField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Length, NumberRange, Optional


class PatientForm(FlaskForm):
    nationalID = StringField("National ID", validators=[DataRequired(), Length(max=255)])
    name = StringField("Full name", validators=[DataRequired(), Length(max=255)])
    datebirth = DateField("Date of birth", validators=[Optional()])
    # CK_patient_gender only accepts 'Male' / 'Female' (or NULL)
    gender = SelectField(
        "Gender",
        choices=[("", "—"), ("Male", "Male · مرد"), ("Female", "Female · زن")],
        validators=[Optional()],
    )
    phone = StringField("Phone", validators=[Optional(), Length(max=255)])
    address = StringField("Address", validators=[Optional(), Length(max=255)])
    insuranceID = SelectField("Insurance plan", coerce=int, validators=[Optional()])


class MedicalRecordForm(FlaskForm):
    preMedicalRecord = TextAreaField("Prior conditions", validators=[Optional(), Length(max=255)])
    predrugconsumption = TextAreaField("Prior drug consumption", validators=[Optional(), Length(max=255)])
    smokingHistory = SelectField(
        "Smoking history",
        choices=[("", "—"), ("never", "Never"), ("former", "Former"), ("current", "Current")],
        validators=[Optional()],
    )
    weight = FloatField("Weight (kg)", validators=[Optional(), NumberRange(min=0, max=500)])
    height = FloatField("Height (cm)", validators=[Optional(), NumberRange(min=0, max=272)])
    bloodpressure = StringField("Blood pressure", validators=[Optional(), Length(max=255)])


class DiagnosisForm(FlaskForm):
    """sp_AddDoctorDiagnosis — CK_doctordiagnosis_source needs an encounter."""
    encounter = SelectField("Encounter", validators=[DataRequired()])
    icdID = SelectField("ICD-10 code", coerce=int, validators=[DataRequired()])
    description = StringField("Clinical note", validators=[Optional(), Length(max=255)])


class PatientAllergyForm(FlaskForm):
    """§5 — either drugID or substanceName (CK_patientallergy_source)."""
    drugID = SelectField("Catalogued drug", coerce=int, validators=[Optional()])
    substanceName = StringField("Other substance", validators=[Optional(), Length(max=255)])
    severity = SelectField(
        "Severity",
        choices=[("Mild", "Mild"), ("Moderate", "Moderate"), ("Severe", "Severe")],
        validators=[DataRequired()],
    )
    reaction = StringField("Reaction", validators=[Optional(), Length(max=255)])


class FollowUpForm(FlaskForm):
    """§2 — patient follow-up / treatment tracking (sp_AddFollowUp)."""
    employeeID = SelectField("Doctor", coerce=int, validators=[DataRequired()])
    doctordiagnosisID = SelectField("Condition tracked", coerce=int, validators=[Optional()])
    followUpDate = DateField("Follow-up date", validators=[DataRequired()])
    newSymptoms = StringField("New symptoms", validators=[Optional(), Length(max=255)])
    progressStatus = SelectField(
        "Progress",
        choices=[("Improving", "Improving"), ("Stable", "Stable"), ("Worsening", "Worsening")],
        validators=[Optional()],
    )
    treatmentChanged = BooleanField("Treatment plan changed")
    changeDescription = StringField("What changed", validators=[Optional(), Length(max=255)])
    nextFollowUpDate = DateField("Next follow-up", validators=[Optional()])


class TreatmentOutcomeForm(FlaskForm):
    """§1 — treatment outcome per diagnosed condition (sp_RecordTreatmentOutcome)."""
    outcomeStatus = SelectField(
        "Outcome",
        choices=[
            ("Recovered", "Recovered"),
            ("Improved", "Improved"),
            ("Unchanged", "Unchanged"),
            ("Worsened", "Worsened"),
            ("Relapsed", "Relapsed"),
            ("Deceased", "Deceased"),
            ("ReferredOut", "Referred out"),
        ],
        validators=[DataRequired()],
    )
    complicationICD_ID = SelectField("Complication (ICD)", coerce=int, validators=[Optional()])
    complicationNote = StringField("Note", validators=[Optional(), Length(max=255)])
    evaluatedbyemployeeID = SelectField("Evaluated by", coerce=int, validators=[Optional()])
