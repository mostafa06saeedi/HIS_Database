from flask_wtf import FlaskForm
from wtforms import DateField, SelectField, StringField
from wtforms.validators import DataRequired, Length, Optional


class AdmissionForm(FlaskForm):
    patientID = SelectField("Patient", validators=[DataRequired()])
    bedID = SelectField("Bed", coerce=int, validators=[DataRequired()])
    employeeID = SelectField("Responsible physician", coerce=int, validators=[Optional()])
    entrydate = DateField("Entry date", validators=[DataRequired()])
    reason = StringField("Reason for admission", validators=[Optional(), Length(max=255)])


class DischargeForm(FlaskForm):
    exitdate = DateField("Exit date", validators=[DataRequired()])


class TransferForm(FlaskForm):
    toBedID = SelectField("Destination bed", coerce=int, validators=[DataRequired()])
    reason = StringField("Reason", validators=[Optional(), Length(max=255)])
