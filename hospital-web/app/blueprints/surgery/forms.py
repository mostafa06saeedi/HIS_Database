from flask_wtf import FlaskForm
from wtforms import DateTimeLocalField, SelectField, StringField
from wtforms.validators import DataRequired, Length, Optional


class ScheduleSurgeryForm(FlaskForm):
    """Same fields as sp_ScheduleSurgery."""
    operatingRoomID = SelectField("Operating room", coerce=int, validators=[DataRequired()])
    patientID = SelectField("Patient", validators=[DataRequired()])
    admissionID = SelectField("Admission (optional)", coerce=int, validators=[Optional()])
    surgeonID = SelectField("Surgeon", coerce=int, validators=[Optional()])
    procedureName = StringField("Procedure", validators=[Optional(), Length(max=255)])
    scheduledStart = DateTimeLocalField(
        "Start time", format="%Y-%m-%dT%H:%M", validators=[DataRequired()]
    )
