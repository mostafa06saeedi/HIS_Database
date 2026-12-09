from flask_wtf import FlaskForm
from wtforms import SelectField, DateField, StringField, BooleanField, SubmitField
from wtforms.validators import DataRequired, Optional, Length


class FollowUpCreateForm(FlaskForm):
    """Like patients/forms.py:FollowUpForm but with a patient picker, for the
    follow-ups page where no patient is selected yet (sp_AddFollowUp)."""
    patientID = SelectField("Patient", validators=[DataRequired()])
    employeeID = SelectField("Doctor", coerce=int, validators=[DataRequired()])
    doctordiagnosisID = SelectField(
        "Diagnosis (optional)", coerce=int, validators=[Optional()]
    )
    followUpDate = DateField("Follow-up date", validators=[DataRequired()])
    newSymptoms = StringField("New symptoms", validators=[Optional(), Length(max=255)])
    progressStatus = SelectField(
        "Progress",
        choices=[("", "-"), ("Improving", "Improving"), ("Stable", "Stable"), ("Worsening", "Worsening")],
        validators=[Optional()],
    )
    treatmentChanged = BooleanField("Treatment changed")
    changeDescription = StringField(
        "What changed",
        validators=[Optional(), Length(max=255)],
    )
    nextFollowUpDate = DateField("Next visit", validators=[Optional()])
    submit = SubmitField("Save follow-up")
