"""
End-to-end smoke test for the HIS web console.

* Builds a throwaway SQLite database from the repository's sample.sql +
  phase2_sample.sql (the same loader the offline demo uses).
* Signs in, renders every page, and drives every write action through the
  real forms — then checks the *database* actually changed, because a 200
  status alone can hide a form that silently failed validation.
* Replays the trigger rules on the demo backend (bed status, lab/IoT
  alerts, inventory, invoice totals, OR status, safety alerts).
* Verifies role-based access and that the patient portal is scoped to the
  signed-in patient.

Run from hospital-web/:   python smoketest.py
It must end with:         All checks passed.
"""
import os
import shutil
import sys
import tempfile
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

TMP_DIR = tempfile.mkdtemp(prefix="his-smoke-")
DB_PATH = os.path.join(TMP_DIR, "smoke.db")
os.environ["DATABASE_URL"] = "sqlite:///" + DB_PATH.replace("\\", "/")
os.environ["LOGIN_DISABLED"] = "0"
os.environ["DEMO_AUTOSEED"] = "1"

from app import create_app  # noqa: E402
from app.config import Config  # noqa: E402
from app.extensions import db  # noqa: E402
from app import models as m  # noqa: E402


class TestConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False
    LOGIN_DISABLED = False
    SQLALCHEMY_DATABASE_URI = os.environ["DATABASE_URL"]


PASSWORD = "Passw0rd!"
results = []


def check(label, ok, detail=""):
    results.append((label, bool(ok), detail))
    status = "OK  " if ok else "FAIL"
    suffix = f"  -> {detail}" if (detail and not ok) else ""
    print(f"{status} {label}{suffix}")
    return ok


def get(client, path, expect=200, contains=None):
    response = client.get(path)
    body = response.get_data(as_text=True)
    ok = response.status_code == expect and (contains is None or contains in body)
    detail = f"status={response.status_code}"
    if response.status_code >= 500:
        detail += " " + body[:300]
    check(f"GET {path} -> {expect}", ok, detail)
    return response


def post(client, path, data, label, follow=True):
    response = client.post(path, data=data, follow_redirects=follow)
    ok = response.status_code in (200, 302)
    check(f"POST {label}", ok, f"status={response.status_code}")
    return response


def login(client, username, password=PASSWORD):
    client.post("/auth/logout")
    response = client.post("/auth/login", data={"username": username, "password": password})
    return response.status_code == 302


def account_for(role):
    return m.UserAccount.query.filter_by(role=role).order_by(m.UserAccount.id).first().username


app = create_app(TestConfig)
client = app.test_client()

with app.app_context():
    print(f"Demo database: {m.Patient.query.count()} patients, {m.Appointment.query.count()} appointments, "
          f"{m.UserAccount.query.count()} accounts\n")

    # ------------------------------------------------------------ public
    print("--- public & authentication ---")
    response = client.get("/")
    check("anonymous / redirects to login", response.status_code == 302 and "/auth/login" in response.headers["Location"])
    get(client, "/auth/login", contains="Demo accounts")
    get(client, "/health", contains='"status"')
    bad = client.post("/auth/login", data={"username": "betty.miller", "password": "wrong"})
    check("wrong password rejected", "Incorrect password" in bad.get_data(as_text=True))
    check("manager signs in", login(client, account_for("Manager")))

    # ------------------------------------------------- reference data
    patient = m.Patient.query.order_by(m.Patient.nationalID).first()
    admission = m.Admission.query.filter(m.Admission.exitdate.is_(None)).first()
    appointment = m.Appointment.query.order_by(m.Appointment.id).first()
    lab_request = m.LabImagingRequest.query.first()
    prescription = m.Prescription.query.first()
    invoice = m.Invoice.query.first()
    employee = m.Employee.query.first()
    device = m.IoTDevice.query.first()

    # ------------------------------------------------------- page sweep
    print("\n--- page sweep (Manager) ---")
    pages = [
        "/", "/api/live", "/api/notifications", "/api/search?q=ma", "/search?q=ma",
        "/patients/", "/patients/?q=a&status=inpatient&gender=Female", "/patients/?page=2", "/patients/new",
        f"/patients/{patient.nationalID}", f"/patients/{patient.nationalID}/edit",
        "/appointments/", "/appointments/?scope=all", "/appointments/?scope=upcoming&status=Scheduled",
        "/appointments/?scope=past&page=2", "/appointments/new", f"/appointments/{appointment.id}/reschedule",
        "/admissions/", "/admissions/?show=all", "/admissions/?show=discharged&q=a", "/admissions/beds",
        "/admissions/new", f"/admissions/{admission.id}",
        "/lab/", "/lab/?status=Completed&type=Lab", "/lab/new", f"/lab/new?patient={patient.nationalID}",
        f"/lab/requests/{lab_request.id}", "/lab/alerts", "/lab/alerts?status=all",
        "/pharmacy/", "/pharmacy/?status=all", "/pharmacy/new", f"/pharmacy/{prescription.id}",
        "/pharmacy/drugs", "/pharmacy/drugs?q=am",
        "/inventory/", "/inventory/?type=IN",
        "/financial/", "/financial/?status=Unpaid&q=a", "/financial/new", f"/financial/{invoice.id}",
        f"/financial/{invoice.id}/print",
        "/staff/", "/staff/?type=doctor", "/staff/?type=nurse&q=a", f"/staff/{employee.id}", "/staff/shifts",
        f"/staff/shifts?week={(date.today() - timedelta(days=7)).isoformat()}",
        "/iot/", "/iot/?status=Active", "/iot/devices/new", f"/iot/devices/{device.id}",
        "/iot/alerts", "/iot/alerts?status=all&severity=Critical", "/iot/thresholds",
        "/followups/", "/followups/?scope=all", "/followups/?scope=overdue", "/followups/new",
        "/surgery/", "/surgery/?status=all", "/surgery/new",
        "/safety/", "/safety/?status=all",
        "/reports/", "/users/", "/users/?role=Doctor", "/users/new", "/auth/profile",
    ]
    for page in pages:
        get(client, page)
    for name in ["disease-frequency", "department-kpis", "busiest-departments", "drug-consumption"]:
        get(client, f"/reports/export/{name}.csv")
    get(client, "/definitely-not-a-page", expect=404)

    # --------------------------------------------------------- patients
    print("\n--- patients ---")
    new_id = "999-00-0001"
    insurance = m.Insurance.query.filter_by(isActive=True).order_by(m.Insurance.coveragepercent.desc()).first()
    post(client, "/patients/new", {
        "nationalID": new_id, "name": "Smoke Test Patient", "datebirth": "1990-04-12",
        "gender": "Female", "phone": "555-000-1111", "address": "1 Test Street", "insuranceID": insurance.id,
    }, "register patient")
    db.session.expire_all()
    new_patient = db.session.get(m.Patient, new_id)
    check("patient row created", new_patient is not None and new_patient.gender == "Female")
    post(client, f"/patients/{new_id}/edit", {
        "nationalID": new_id, "name": "Smoke Test Patient", "datebirth": "1990-04-12", "gender": "Female",
        "phone": "555-000-2222", "address": "2 Test Street", "insuranceID": insurance.id,
    }, "edit patient")
    db.session.expire_all()
    check("patient updated", db.session.get(m.Patient, new_id).phone == "555-000-2222")
    post(client, f"/patients/{new_id}/medical-record", {
        "preMedicalRecord": "Asthma", "predrugconsumption": "Salbutamol", "smokingHistory": "never",
        "weight": "64", "height": "170", "bloodpressure": "118/76",
    }, "save medical record")
    db.session.expire_all()
    record = db.session.get(m.Patient, new_id).medical_record
    check("medical record saved with BMI", record is not None and record.bmi == 22.1, f"bmi={record.bmi if record else None}")

    # ------------------------------------------------------ appointments
    print("\n--- appointments ---")
    doctor = m.Employee.query.join(m.Doctor, m.Doctor.employeeID == m.Employee.id).first()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    booking = {
        "patientID": new_id, "departmentID": doctor.departmentID, "employeeID": doctor.id,
        "date": tomorrow, "time": "08:00", "appointment_type": "InPerson",
    }
    before = m.Appointment.query.count()
    post(client, "/appointments/new", booking, "book appointment")
    check("appointment inserted (INSTEAD OF-safe insert)", m.Appointment.query.count() == before + 1)
    response = client.post("/appointments/new", data=booking, follow_redirects=True)
    check("double booking blocked", m.Appointment.query.count() == before + 1
          and "already has an appointment" in response.get_data(as_text=True))
    booked = m.Appointment.query.filter_by(patientID=new_id).order_by(m.Appointment.id.desc()).first()
    post(client, f"/appointments/{booked.id}/check-in", {}, "check in")
    post(client, f"/appointments/{booked.id}/start-service", {}, "start visit")
    post(client, f"/appointments/{booked.id}/check-out", {}, "complete visit")
    db.session.expire_all()
    booked = db.session.get(m.Appointment, booked.id)
    check("visit completed with timing", booked.status == "Completed" and booked.wait_minutes is not None)

    second = dict(booking, time="09:00")
    post(client, "/appointments/new", second, "book second appointment")
    other = m.Appointment.query.filter_by(patientID=new_id, status="Scheduled").first()
    post(client, f"/appointments/{other.id}/reschedule", {"date": tomorrow, "time": "10:30"}, "reschedule")
    db.session.expire_all()
    other = db.session.get(m.Appointment, other.id)
    check("appointment rescheduled", other.status == "Rescheduled" and other.time.strftime("%H:%M") == "10:30")
    post(client, f"/appointments/{other.id}/cancel", {}, "cancel appointment")
    db.session.expire_all()
    check("appointment cancelled", db.session.get(m.Appointment, other.id).status == "Cancelled")

    # ---------------------------------------------------- clinical data
    print("\n--- diagnoses, allergies, follow-ups, outcomes ---")
    icd = m.ICDDisease.query.first()
    post(client, f"/patients/{new_id}/diagnoses", {"encounter": f"apt-{booked.id}", "icdID": icd.id, "description": "smoke"}, "add diagnosis")
    diagnosis = m.DoctorDiagnosis.query.filter_by(appointmentID=booked.id).first()
    check("diagnosis recorded", diagnosis is not None)
    allergy_drug = m.Drug.query.order_by(m.Drug.id).first()
    post(client, f"/patients/{new_id}/allergies", {"drugID": allergy_drug.id, "substanceName": "", "severity": "Severe", "reaction": "Rash"}, "add allergy")
    check("allergy recorded", m.PatientAllergy.query.filter_by(patientID=new_id).count() == 1)
    count = m.FollowUp.query.filter_by(patientID=new_id).count()
    client.post(f"/patients/{new_id}/followups", data={
        "employeeID": doctor.id, "doctordiagnosisID": diagnosis.id, "followUpDate": date.today().isoformat(),
        "progressStatus": "Improving", "treatmentChanged": "y", "changeDescription": "",
    })
    check("follow-up without change description rejected", m.FollowUp.query.filter_by(patientID=new_id).count() == count)
    post(client, f"/patients/{new_id}/followups", {
        "employeeID": doctor.id, "doctordiagnosisID": diagnosis.id, "followUpDate": date.today().isoformat(),
        "newSymptoms": "none", "progressStatus": "Improving", "treatmentChanged": "y",
        "changeDescription": "Dose reduced", "nextFollowUpDate": (date.today() + timedelta(days=14)).isoformat(),
    }, "add follow-up")
    check("follow-up recorded", m.FollowUp.query.filter_by(patientID=new_id).count() == count + 1)
    post(client, f"/patients/{new_id}/diagnoses/{diagnosis.id}/outcome", {
        "outcomeStatus": "Improved", "complicationICD_ID": 0, "complicationNote": "", "evaluatedbyemployeeID": doctor.id,
    }, "record outcome")
    check("treatment outcome recorded", m.TreatmentOutcome.query.filter_by(doctordiagnosisID=diagnosis.id).count() == 1)
    get(client, f"/patients/{new_id}", contains="Smoke Test Patient")

    # ------------------------------------------------------- admissions
    print("\n--- admissions & transfers ---")
    free_beds = m.Bed.query.filter_by(status="Free").order_by(m.Bed.id).limit(2).all()
    post(client, "/admissions/new", {
        "patientID": new_id, "bedID": free_beds[0].id, "employeeID": doctor.id,
        "entrydate": date.today().isoformat(), "reason": "Smoke test observation",
    }, "admit patient")
    db.session.expire_all()
    stay = m.Admission.query.filter_by(patientID=new_id).first()
    check("admission created + bed occupied", stay is not None and db.session.get(m.Bed, free_beds[0].id).status == "Occupied")
    before = m.Admission.query.count()
    client.post("/admissions/new", data={"patientID": new_id, "bedID": free_beds[1].id, "employeeID": doctor.id,
                                         "entrydate": date.today().isoformat(), "reason": "dup"})
    check("second active admission rejected", m.Admission.query.count() == before)
    post(client, f"/admissions/{stay.id}/transfer", {"toBedID": free_beds[1].id, "reason": "ward change"}, "transfer patient")
    db.session.expire_all()
    check("transfer frees old bed / occupies new",
          db.session.get(m.Bed, free_beds[0].id).status == "Free"
          and db.session.get(m.Bed, free_beds[1].id).status == "Occupied"
          and m.PatientTransfer.query.filter_by(admissionID=stay.id).count() == 1)
    get(client, f"/admissions/{stay.id}", contains="Transfer history")

    # -------------------------------------------------------------- lab
    print("\n--- lab & imaging ---")
    post(client, "/lab/new", {"patientID": new_id, "encounter": f"adm-{stay.id}", "employeeID": doctor.id, "type": "Lab"}, "lab request")
    lab = m.LabImagingRequest.query.filter_by(admissionID=stay.id).first()
    check("lab request created", lab is not None and lab.status == "Requested")
    post(client, f"/lab/requests/{lab.id}/start", {}, "start lab processing")
    glucose = m.IsCritical.query.filter_by(type="Glucose").first()
    post(client, f"/lab/requests/{lab.id}/result", {"reference": glucose.id, "value": "260", "reportedBy": employee.id, "description": "fasting"}, "record critical result")
    db.session.expire_all()
    lab = db.session.get(m.LabImagingRequest, lab.id)
    alert = m.LabAlert.query.filter_by(labResultID=lab.results[0].id).first() if lab.results else None
    check("critical result raised lab alert (trigger mirror)", lab.status == "Completed" and alert is not None and alert.doctorID == doctor.id)
    post(client, f"/lab/alerts/{alert.id}/acknowledge", {}, "confirm lab alert")
    post(client, f"/lab/alerts/{alert.id}/resolve", {}, "resolve lab alert")
    db.session.expire_all()
    check("lab alert resolved", db.session.get(m.LabAlert, alert.id).status == "Resolved")
    get(client, f"/lab/requests/{lab.id}", contains="Lab alert")

    # --------------------------------------------------------- pharmacy
    print("\n--- pharmacy & safety ---")
    post(client, "/pharmacy/new", {"patientID": new_id, "encounter": f"adm-{stay.id}", "employeeID": doctor.id}, "new prescription")
    rx = m.Prescription.query.filter_by(patientID=new_id).first()
    check("prescription created", rx is not None and rx.status == "Pending")
    post(client, f"/pharmacy/{rx.id}/items", {"drugID": allergy_drug.id, "dose": "500mg", "duration": "5 days", "quantity": 10}, "add allergenic drug")
    item = m.PrescriptionItem.query.filter_by(prescriptionID=rx.id, drugID=allergy_drug.id).first()
    check("allergy safety alert logged (trigger mirror)", item is not None and
          m.PrescriptionSafetyAlert.query.filter_by(prescriptionItemID=item.id, alertType="Allergy").count() == 1)
    severe = m.DrugInteraction.query.filter_by(severity="Severe").first()
    if severe is None:
        drug_a, drug_b = m.Drug.query.order_by(m.Drug.id.desc()).limit(2).all()
        post(client, "/pharmacy/drugs", {"ix-drugID1": drug_a.id, "ix-drugID2": drug_b.id, "ix-severity": "Severe", "ix-description": "smoke"}, "record severe interaction")
        severe = m.DrugInteraction.query.filter_by(severity="Severe").first()
    post(client, f"/pharmacy/{rx.id}/items", {"drugID": severe.drugID1, "dose": "1", "duration": "1 day", "quantity": 2}, "add first drug of severe pair")
    before = m.PrescriptionItem.query.filter_by(prescriptionID=rx.id).count()
    response = client.post(f"/pharmacy/{rx.id}/items", data={"drugID": severe.drugID2, "dose": "1", "duration": "1 day", "quantity": 2}, follow_redirects=True)
    check("severe interaction rejected (sp_AddPrescriptionItem rule)",
          m.PrescriptionItem.query.filter_by(prescriptionID=rx.id).count() == before
          and "Severe drug interaction" in response.get_data(as_text=True))
    storage = m.Storage.query.order_by(m.Storage.inventory.desc()).first()
    level = storage.inventory
    units = sum(i.quantity for i in m.PrescriptionItem.query.filter_by(prescriptionID=rx.id))
    post(client, f"/pharmacy/{rx.id}/dispense", {"storageID": storage.id}, "dispense prescription")
    db.session.expire_all()
    check("dispensed + inventory reduced", db.session.get(m.Prescription, rx.id).status == "Dispensed"
          and db.session.get(m.Storage, storage.id).inventory == level - units)
    safety = m.PrescriptionSafetyAlert.query.filter(m.PrescriptionSafetyAlert.acknowledgedAt.is_(None)).first()
    post(client, f"/safety/{safety.id}/acknowledge", {"employeeID": employee.id}, "acknowledge safety alert")
    db.session.expire_all()
    check("safety alert acknowledged", db.session.get(m.PrescriptionSafetyAlert, safety.id).acknowledgedAt is not None)
    post(client, "/pharmacy/drugs", {"drug-name": "Smokecillin 250mg", "drug-type": "Antibiotic", "drug-description": "test"}, "add drug")
    check("drug added", m.Drug.query.filter_by(name="Smokecillin 250mg").count() == 1)
    get(client, f"/pharmacy/{rx.id}", contains="Safety alerts")

    # -------------------------------------------------------- inventory
    print("\n--- inventory ---")
    small = m.Storage.query.order_by(m.Storage.inventory).first()
    level = small.inventory
    post(client, "/inventory/movement", {"mv-storageID": small.id, "mv-drugID": allergy_drug.id, "mv-type": "IN", "mv-quantity": 50, "mv-reason": "restock"}, "receive stock")
    db.session.expire_all()
    check("stock IN raises inventory", db.session.get(m.Storage, small.id).inventory == level + 50)
    client.post("/inventory/movement", data={"mv-storageID": small.id, "mv-drugID": allergy_drug.id, "mv-type": "OUT", "mv-quantity": 999999, "mv-reason": "too much"})
    db.session.expire_all()
    check("over-issue rejected (no negative stock)", db.session.get(m.Storage, small.id).inventory == level + 50)
    post(client, "/inventory/storage", {"st-name": "Smoke Store", "st-type": "Ward", "st-inventory": 5}, "add storage location")
    check("storage location added", m.Storage.query.filter_by(name="Smoke Store").count() == 1)

    # -------------------------------------------------------- financial
    print("\n--- billing ---")
    post(client, "/financial/new", {"patientID": new_id, "encounter": f"adm-{stay.id}", "paymentmethodID": 0}, "open invoice")
    bill = m.Invoice.query.filter_by(patientID=new_id).first()
    check("invoice opened", bill is not None and bill.status == "Unpaid")
    post(client, f"/financial/{bill.id}/items", {"item-item": "Room charge", "item-type": "Room", "item-description": "1 day", "item-amount": "300"}, "add line item")
    post(client, f"/financial/{bill.id}/items", {"item-item": "Lab panel", "item-type": "Lab", "item-description": "", "item-amount": "100"}, "add second line item")
    db.session.expire_all()
    bill = db.session.get(m.Invoice, bill.id)
    coverage = insurance.coveragepercent or 0
    check("totals + insurance split recalculated (trigger mirror)",
          bill.total_amount == 400 and abs(bill.insuranceAmount - 400 * coverage / 100) < 0.01,
          f"total={bill.total_amount} ins={bill.insuranceAmount}")
    post(client, f"/financial/{bill.id}/payments", {"pay-amount": "150", "pay-paymentmethodID": 1, "pay-type": "Payment"}, "partial payment")
    db.session.expire_all()
    check("partially paid", db.session.get(m.Invoice, bill.id).status == "PartiallyPaid")
    post(client, f"/financial/{bill.id}/payments", {"pay-amount": "250", "pay-paymentmethodID": 4, "pay-type": "Payment"}, "settle invoice")
    db.session.expire_all()
    check("paid in full", db.session.get(m.Invoice, bill.id).status == "Paid")
    get(client, f"/financial/{bill.id}/print", contains="INVOICE")

    # -------------------------------------------------------------- IoT
    print("\n--- IoT devices & alerts ---")
    post(client, "/iot/devices/new", {"type": "Vital Signs Wristband", "macaddress": "SM:OK:E0:00:00:01", "status": "Active", "installationdate": date.today().isoformat()}, "register device")
    wristband = m.IoTDevice.query.filter_by(macaddress="SM:OK:E0:00:00:01").first()
    check("device registered", wristband is not None)
    post(client, f"/iot/devices/{wristband.id}/assign", {"assign-patientID": new_id, "assign-departmentID": 0}, "assign device")
    db.session.expire_all()
    wristband = db.session.get(m.IoTDevice, wristband.id)
    check("device assigned to patient + active stay", wristband.current_assignment is not None
          and wristband.current_assignment.admissionID == stay.id)
    post(client, f"/iot/devices/{wristband.id}/readings", {"reading-type": "HeartRate", "reading-value": "142", "reading-unit": ""}, "out-of-range reading")
    reading = m.Log.query.filter_by(deviceID=wristband.id).first()
    vital_alert = m.Alert.query.filter_by(logID=reading.id).first() if reading else None
    check("vital alert raised (trigger mirror)", vital_alert is not None and vital_alert.status == "Unreviewed")
    post(client, f"/iot/devices/{wristband.id}/readings", {"reading-type": "HeartRate", "reading-value": "76", "reading-unit": "bpm"}, "normal reading")
    check("normal reading raises no alert", m.Alert.query.join(m.Log).filter(m.Log.deviceID == wristband.id).count() == 1)
    post(client, f"/iot/alerts/{vital_alert.id}/acknowledge", {"employeeID": employee.id}, "acknowledge vital alert")
    post(client, f"/iot/alerts/{vital_alert.id}/resolve", {}, "resolve vital alert")
    db.session.expire_all()
    check("vital alert resolved", db.session.get(m.Alert, vital_alert.id).status == "Resolved")
    post(client, "/iot/thresholds", {"measurementType": "HeartRate", "minValue": "50", "maxValue": "130", "severity": "Moderate", "patientID": new_id}, "patient-specific threshold")
    custom = m.AlertThreshold.query.filter_by(patientID=new_id).first()
    check("patient-specific threshold saved", custom is not None and custom.isGlobal is False)
    post(client, f"/iot/devices/{wristband.id}/readings", {"reading-type": "HeartRate", "reading-value": "125", "reading-unit": "bpm"}, "reading within patient override")
    check("patient override beats global threshold", m.Alert.query.join(m.Log).filter(m.Log.deviceID == wristband.id).count() == 1)
    post(client, f"/iot/thresholds/{custom.id}/delete", {}, "delete threshold")
    check("threshold deleted", db.session.get(m.AlertThreshold, custom.id) is None)
    post(client, f"/iot/devices/{wristband.id}/status", {"status": "UnderMaintenance"}, "device status")
    post(client, f"/iot/devices/{wristband.id}/unassign", {}, "unassign device")
    db.session.expire_all()
    check("device unassigned", db.session.get(m.IoTDevice, wristband.id).current_assignment is None)

    # ---------------------------------------------------------- surgery
    print("\n--- surgery & OR ---")
    room = m.OperatingRoom.query.filter_by(status="Free").first()
    surgeon = m.Surgeon.query.first()
    start = (date.today() + timedelta(days=1)).isoformat() + "T09:30"
    post(client, "/surgery/new", {"operatingRoomID": room.id, "patientID": new_id, "admissionID": stay.id,
                                  "surgeonID": surgeon.employeeID, "procedureName": "Smoke appendectomy", "scheduledStart": start}, "schedule surgery")
    op = m.SurgeryRecord.query.filter_by(patientID=new_id).first()
    check("surgery scheduled", op is not None and op.status == "Scheduled")
    post(client, f"/surgery/{op.id}/start", {}, "start surgery")
    db.session.expire_all()
    check("OR occupied while operating", db.session.get(m.OperatingRoom, room.id).status == "Occupied")
    get(client, "/surgery/", contains="Smoke appendectomy")
    post(client, f"/surgery/{op.id}/complete", {}, "complete surgery")
    db.session.expire_all()
    check("OR freed after surgery", db.session.get(m.OperatingRoom, room.id).status == "Free"
          and db.session.get(m.SurgeryRecord, op.id).status == "Completed")

    # --------------------------------------------------- staff & shifts
    print("\n--- staff shifts ---")
    post(client, "/staff/shifts/new", {"shift-shiftDate": date.today().isoformat(), "shift-shiftType": "Night", "shift-startTime": "23:00", "shift-endTime": "07:00"}, "create shift")
    night = m.Shift.query.filter_by(shiftDate=date.today(), shiftType="Night").order_by(m.Shift.id.desc()).first()
    check("shift created", night is not None)
    post(client, "/staff/shifts/assign", {"assign-employeeID": employee.id, "assign-shiftID": night.id}, "assign shift")
    assignment = m.EmployeeShift.query.filter_by(shiftID=night.id, employeeID=employee.id).first()
    check("employee assigned", assignment is not None)
    post(client, f"/staff/shifts/assignments/{assignment.id}/remove", {}, "remove shift assignment")
    check("assignment removed", m.EmployeeShift.query.filter_by(shiftID=night.id).count() == 0)

    # ---------------------------------------------------------- reports
    print("\n--- reports ---")
    post(client, "/reports/refresh-daily-stats", {}, "refresh daily stats")
    check("daily snapshot for today", m.DailyDepartmentStats.query.filter_by(statDate=date.today()).count() == m.Department.query.count())

    # --------------------------------------------------------- discharge
    print("\n--- discharge ---")
    bed_id = db.session.get(m.Admission, stay.id).bedID
    post(client, f"/admissions/{stay.id}/discharge", {"exitdate": date.today().isoformat()}, "discharge patient")
    db.session.expire_all()
    check("discharged + bed released", db.session.get(m.Admission, stay.id).exitdate == date.today()
          and db.session.get(m.Bed, bed_id).status == "Free")

    # ---------------------------------------------------------- accounts
    print("\n--- user accounts ---")
    post(client, "/users/new", {"username": "smoke.patient", "password": "secret123", "role": "Patient", "employeeID": 0, "patientID": new_id}, "create patient account")
    created = m.UserAccount.query.filter_by(username="smoke.patient").first()
    check("account created", created is not None and created.role == "Patient")
    client.post("/users/new", data={"username": "bad.doctor", "password": "secret123", "role": "Doctor", "employeeID": m.Nurse.query.first().employeeID, "patientID": ""})
    check("role/subtype mismatch rejected", m.UserAccount.query.filter_by(username="bad.doctor").count() == 0)
    post(client, f"/users/{created.id}/reset", {"password": "newsecret1"}, "reset password")
    post(client, f"/users/{created.id}/toggle", {}, "deactivate account")
    check("deactivated account can't sign in", not login(client, "smoke.patient", "newsecret1"))
    login(client, account_for("Manager"))
    post(client, f"/users/{created.id}/toggle", {}, "reactivate account")

    # ------------------------------------------------- role-based access
    print("\n--- role-based access ---")
    matrix = {
        "Doctor": {"/reports/": 200, "/patients/": 200, "/inventory/": 403, "/users/": 403},
        "Nurse": {"/iot/alerts": 200, "/admissions/": 200, "/financial/": 403, "/users/": 403},
        "Pharmacist": {"/pharmacy/": 200, "/inventory/": 200, "/admissions/": 403},
        "LabTech": {"/lab/": 200, "/patients/": 403, "/pharmacy/": 403},
        "Reception": {"/financial/": 200, "/appointments/": 200, "/lab/": 403},
    }
    for role, expectations in matrix.items():
        check(f"{role} signs in", login(client, account_for(role)))
        get(client, "/")
        for path, code in expectations.items():
            get(client, path, expect=code)

    # ------------------------------------------------------ patient portal
    print("\n--- patient portal ---")
    check("patient signs in", login(client, "smoke.patient", "newsecret1"))
    response = client.get("/")
    check("patient lands on the portal", response.status_code == 302 and "/portal" in response.headers["Location"])
    get(client, "/portal/", contains="Smoke")
    for page in ["/portal/appointments", "/portal/results", "/portal/prescriptions", "/portal/bills", "/portal/appointments/book"]:
        get(client, page)
    get(client, "/patients/", expect=403)
    get(client, "/api/search?q=a", expect=403)
    portal_booking = {"departmentID": doctor.departmentID, "employeeID": doctor.id,
                      "date": (date.today() + timedelta(days=3)).isoformat(), "time": "11:15", "appointment_type": "Online"}
    post(client, "/portal/appointments/book", portal_booking, "patient books online visit")
    mine = m.Appointment.query.filter_by(patientID=new_id, appointment_type="Online").first()
    check("portal booking stored for the signed-in patient", mine is not None)
    foreign = m.Appointment.query.filter(m.Appointment.patientID != new_id, m.Appointment.status == "Scheduled").first()
    get(client, f"/portal/appointments/{foreign.id}/cancel", expect=405)
    response = client.post(f"/portal/appointments/{foreign.id}/cancel")
    check("cannot cancel another patient's appointment", response.status_code == 404)
    post(client, f"/portal/appointments/{mine.id}/cancel", {}, "patient cancels own visit")
    db.session.expire_all()
    check("own visit cancelled", db.session.get(m.Appointment, mine.id).status == "Cancelled")

    client.post("/auth/logout")
    response = client.get("/patients/")
    check("signed out -> login wall", response.status_code == 302)

    db.session.remove()
    db.engine.dispose()

failures = [r for r in results if not r[1]]
print("\n=== SUMMARY ===")
print(f"{len(results) - len(failures)} / {len(results)} checks passed")
shutil.rmtree(TMP_DIR, ignore_errors=True)
if failures:
    print(f"{len(failures)} FAILURE(S):")
    for label, _, detail in failures:
        print(f"  - {label}  {detail}")
    sys.exit(1)
print("All checks passed.")
