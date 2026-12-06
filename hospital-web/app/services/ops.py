"""
Clinical & business operations used by the web console.

Each function mirrors a stored procedure from procedures.sql /
phase2_procedures.sql / security_login_system.sql and keeps both database
backends honest:

* SQL Server — the T-SQL triggers enforce the rules (bed status, lab/IoT
  alert generation, inventory and invoice totals). The app writes the base
  rows and surfaces any RAISERROR message as a friendly error.
* SQLite demo — `mirror_triggers()` is True and the same side-effects are
  reproduced here in Python so the offline demo behaves like the real thing.
"""
import hashlib
import hmac
import uuid
from contextlib import contextmanager
from datetime import date, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.exc import DBAPIError

from app.extensions import db
from app.models import (
    Admission,
    AdminStaff,
    DailyDepartmentStats,
    Department,
    Alert,
    AlertThreshold,
    Appointment,
    Bed,
    DeviceTransfer,
    Doctor,
    DrugInteraction,
    Employee,
    EmployeeShift,
    Invoice,
    InvoiceItem,
    IoTDevice,
    IsCritical,
    LabAlert,
    LabImagingRequest,
    LabResult,
    Log,
    Nurse,
    Patient,
    PatientAllergy,
    PatientTransfer,
    Payment,
    Prescription,
    PrescriptionItem,
    PrescriptionSafetyAlert,
    Shift,
    Storage,
    StorageTransaction,
    SurgeryRecord,
    UserAccount,
)
from app.services.backend import db_error_message, mirror_triggers


class OperationError(Exception):
    """A business-rule rejection whose message is safe to show to users."""


@contextmanager
def guarded(fallback):
    """Run DB work; turn trigger/constraint errors into OperationError."""
    try:
        yield
        db.session.commit()
    except OperationError:
        db.session.rollback()
        raise
    except DBAPIError as exc:
        db.session.rollback()
        raise OperationError(db_error_message(exc, fallback)) from exc


def _now():
    return datetime.now().replace(microsecond=0)


# ---------------------------------------------------------------------------
# Admissions (sp_AdmitPatient / sp_DischargePatient / sp_TransferPatient)
# ---------------------------------------------------------------------------

def admit_patient(patient_id, bed_id, employee_id=None, entrydate=None,
                  reason=None, appointment_id=None):
    patient = db.session.get(Patient, patient_id)
    if patient is None:
        raise OperationError("Patient not found.")
    active = patient.active_admission
    if active is not None:
        raise OperationError(
            f"{patient.name} already has an active admission (#{active.id})."
        )
    bed = db.session.get(Bed, bed_id)
    if bed is None or bed.status != "Free":
        raise OperationError("Selected bed is not currently free.")

    admission = Admission(
        patientID=patient.nationalID,
        bedID=bed.id,
        employeeID=employee_id or None,
        appointmentID=appointment_id or None,
        entrydate=entrydate or date.today(),
        reason=reason or None,
    )
    with guarded("The database rejected this admission — the bed may no longer be free."):
        db.session.add(admission)
        if mirror_triggers():  # trg_admission_bed_occupy
            bed.status = "Occupied"
    return admission


def discharge_patient(admission, exitdate=None):
    if not admission.is_active:
        raise OperationError("This admission is already closed.")
    exitdate = exitdate or date.today()
    if admission.entrydate and exitdate < admission.entrydate:
        raise OperationError("Exit date can't be before the entry date.")

    with guarded("The database rejected this discharge."):
        admission.exitdate = exitdate
        if mirror_triggers() and admission.bed:  # trg_admission_bed_free
            admission.bed.status = "Free"
        for transfer in DeviceTransfer.query.filter_by(
            admissionID=admission.id, unassignedAt=None
        ):
            transfer.unassignedAt = exitdate
    return admission


def transfer_patient(admission, to_bed_id, reason=None):
    if not admission.is_active:
        raise OperationError("Only active admissions can be transferred.")
    new_bed = db.session.get(Bed, to_bed_id) if to_bed_id else None
    if new_bed is None or new_bed.status != "Free":
        raise OperationError("Destination bed is not free.")
    if new_bed.id == admission.bedID:
        raise OperationError("The patient is already in that bed.")

    old_bed = admission.bed
    now = _now()
    record = PatientTransfer(
        date=now.date(),
        time=now.time(),
        reason=reason or None,
        admissionID=admission.id,
        fromBedID=old_bed.id if old_bed else None,
        toBedID=new_bed.id,
    )
    with guarded("The database rejected this transfer — the destination bed may no longer be free."):
        db.session.add(record)
        if mirror_triggers():  # trg_patienttransfer_bed_update
            if old_bed:
                old_bed.status = "Free"
            new_bed.status = "Occupied"
        admission.bedID = new_bed.id
    return record


# ---------------------------------------------------------------------------
# Appointments (sp_BookAppointment / sp_CancelAppointment / sp_Reschedule...)
# ---------------------------------------------------------------------------

def doctor_is_busy(employee_id, on_date, at_time, exclude_id=None):
    """Mirrors trg_appointment_prevent_conflict."""
    query = Appointment.query.filter(
        Appointment.employeeID == employee_id,
        Appointment.date == on_date,
        Appointment.time == at_time,
        Appointment.status != "Cancelled",
    )
    if exclude_id:
        query = query.filter(Appointment.id != exclude_id)
    return db.session.query(query.exists()).scalar()


def book_appointment(patient_id, employee_id, department_id, on_date, at_time,
                     appointment_type="InPerson"):
    if on_date < date.today():
        raise OperationError("Appointments can't be booked in the past.")
    if doctor_is_busy(employee_id, on_date, at_time):
        raise OperationError(
            "The selected doctor already has an appointment at this date and time."
        )

    # appointment has an INSTEAD OF INSERT trigger on SQL Server, so neither
    # OUTPUT inserted.id nor SCOPE_IDENTITY() can return the new key. Insert
    # "inline" and read the row back, exactly like sp_BookAppointment does.
    statement = Appointment.__table__.insert().inline().values(
        employeeID=employee_id,
        patientID=patient_id,
        departmentID=department_id,
        date=on_date,
        time=at_time,
        status="Scheduled",
        appointment_type=appointment_type,
    )
    with guarded("The database rejected this booking."):
        db.session.execute(statement)
        new_id = db.session.execute(
            select(func.max(Appointment.id)).where(
                Appointment.employeeID == employee_id,
                Appointment.patientID == patient_id,
                Appointment.date == on_date,
                Appointment.time == at_time,
            )
        ).scalar()
    return db.session.get(Appointment, new_id)


def cancel_appointment(appointment):
    if not appointment.is_open:
        raise OperationError("Only open appointments can be cancelled.")
    with guarded("The database rejected this change."):
        appointment.status = "Cancelled"
    return appointment


def reschedule_appointment(appointment, on_date, at_time):
    if not appointment.is_open:
        raise OperationError("Only open appointments can be rescheduled.")
    if on_date < date.today():
        raise OperationError("Pick a date in the future.")
    if doctor_is_busy(appointment.employeeID, on_date, at_time, exclude_id=appointment.id):
        raise OperationError("The doctor is already booked at that date and time.")
    with guarded("The database rejected this change."):
        appointment.date = on_date
        appointment.time = at_time
        appointment.status = "Rescheduled"
        appointment.checkInTime = None
        appointment.serviceStartTime = None
    return appointment


def check_in(appointment):
    if not appointment.is_open or appointment.checkInTime:
        raise OperationError("This appointment can't be checked in.")
    with guarded("The database rejected this change."):
        appointment.checkInTime = _now()
    return appointment


def start_visit(appointment):
    if not appointment.checkInTime or appointment.serviceStartTime:
        raise OperationError("Check the patient in before starting the visit.")
    with guarded("The database rejected this change."):
        appointment.serviceStartTime = max(_now(), appointment.checkInTime)
    return appointment


def complete_visit(appointment):
    if not appointment.is_open:
        raise OperationError("This appointment is already closed.")
    now = _now()
    with guarded("The database rejected this change."):
        if not appointment.checkInTime:
            appointment.checkInTime = now
        if not appointment.serviceStartTime:
            appointment.serviceStartTime = max(now, appointment.checkInTime)
        appointment.checkOutTime = max(now, appointment.serviceStartTime)
        appointment.status = "Completed"
    return appointment


# ---------------------------------------------------------------------------
# Lab & imaging (sp_RequestLabImaging / sp_RecordLabResult / lab alerts)
# ---------------------------------------------------------------------------

def request_lab(employee_id, kind, appointment_id=None, admission_id=None):
    if not appointment_id and not admission_id:
        raise OperationError("Link the request to an appointment or an admission.")
    lab_request = LabImagingRequest(
        employeeID=employee_id or None,
        appointmentID=appointment_id or None,
        admissionID=admission_id or None,
        type=kind,
        date=date.today(),
        status="Requested",
    )
    with guarded("The database rejected this request."):
        db.session.add(lab_request)
    return lab_request


def start_lab_processing(lab_request):
    if lab_request.status != "Requested":
        raise OperationError("Only new requests can be moved to in-progress.")
    with guarded("The database rejected this change."):
        lab_request.status = "InProgress"
    return lab_request


def _mirror_lab_alert(result, lab_request):
    """trg_labresult_critical_alert: out-of-range numeric result -> labalert."""
    reference = db.session.get(IsCritical, result.isCritical) if result.isCritical else None
    number = result.numeric_value
    if reference is None or number is None:
        return None
    too_low = reference.referenceMin is not None and number < reference.referenceMin
    too_high = reference.referenceMax is not None and number > reference.referenceMax
    if not (too_low or too_high):
        return None
    doctor_id = None
    if lab_request.employeeID and db.session.get(Doctor, lab_request.employeeID):
        doctor_id = lab_request.employeeID
    alert = LabAlert(
        doctorID=doctor_id,
        labResultID=result.id,
        severity="Critical",
        status="Unreviewed",
        createdAt=date.today(),
    )
    db.session.add(alert)
    return alert


def record_lab_result(lab_request, reported_by_id, reference_id, value, description=None):
    if lab_request.status == "Completed" and lab_request.results:
        raise OperationError("This request already has a result.")
    result = LabResult(
        reportedbyemployeeID=reported_by_id or None,
        isCritical=reference_id or None,
        LabimagingrequestID=lab_request.id,
        value=value,
        status="Completed",
        date=date.today(),
        description=description or None,
    )
    with guarded("The database rejected this result."):
        db.session.add(result)
        lab_request.status = "Completed"
        db.session.flush()
        if mirror_triggers():
            _mirror_lab_alert(result, lab_request)
    alert = LabAlert.query.filter_by(labResultID=result.id).first()
    return result, alert


def acknowledge_lab_alert(alert):
    if alert.status == "Resolved":
        raise OperationError("This alert is already resolved.")
    with guarded("The database rejected this change."):
        alert.status = "ConfirmedByNurse"
    return alert


def resolve_lab_alert(alert):
    with guarded("The database rejected this change."):
        alert.status = "Resolved"
        alert.resolvedAt = date.today()
    return alert


# ---------------------------------------------------------------------------
# Pharmacy (sp_IssuePrescription / sp_AddPrescriptionItem / sp_Dispense...)
# ---------------------------------------------------------------------------

def interaction_severity(drug_a, drug_b):
    """fn_CheckDrugInteraction — order-independent pair lookup."""
    if not drug_a or not drug_b or drug_a == drug_b:
        return None
    row = DrugInteraction.query.filter(
        or_(
            (DrugInteraction.drugID1 == drug_a) & (DrugInteraction.drugID2 == drug_b),
            (DrugInteraction.drugID1 == drug_b) & (DrugInteraction.drugID2 == drug_a),
        )
    ).first()
    return row.severity if row else None


def issue_prescription(patient_id, employee_id, appointment_id=None, admission_id=None):
    if not appointment_id and not admission_id:
        raise OperationError("A prescription must come from an appointment or an admission.")
    prescription = Prescription(
        patientID=patient_id,
        employeeID=employee_id or None,
        appointmentID=appointment_id or None,
        admissionID=admission_id or None,
        date=date.today(),
        status="Pending",
    )
    with guarded("The database rejected this prescription."):
        db.session.add(prescription)
    return prescription


def _mirror_safety_alerts(item, prescription):
    """trg_prescriptionitem_safety_check (Phase 2 §5)."""
    others = (
        PrescriptionItem.query.join(Prescription)
        .filter(
            Prescription.patientID == prescription.patientID,
            Prescription.status != "Cancelled",
            PrescriptionItem.id != item.id,
            PrescriptionItem.drugID != item.drugID,
        )
        .all()
    )
    for other in others:
        severity = interaction_severity(item.drugID, other.drugID)
        if severity:
            db.session.add(PrescriptionSafetyAlert(
                prescriptionItemID=item.id,
                alertType="DrugInteraction",
                relatedDrugID=other.drugID,
                severity=severity,
                message="Interaction detected with another active prescription for this patient.",
                createdAt=_now(),
            ))
    allergy = PatientAllergy.query.filter_by(
        patientID=prescription.patientID, drugID=item.drugID
    ).first()
    if allergy:
        # prescriptionsafetyalert only accepts Minor|Moderate|Severe.
        severity = {"Mild": "Minor"}.get(allergy.severity, allergy.severity)
        db.session.add(PrescriptionSafetyAlert(
            prescriptionItemID=item.id,
            alertType="Allergy",
            relatedDrugID=item.drugID,
            severity=severity,
            message="Patient has a recorded allergy to this drug.",
            createdAt=_now(),
        ))


def add_prescription_item(prescription, drug_id, dose, duration, quantity):
    if prescription.status != "Pending":
        raise OperationError("Only pending prescriptions can be changed.")
    if not quantity or quantity <= 0:
        raise OperationError("Quantity must be greater than zero.")

    warnings = []
    for existing in prescription.items:
        severity = interaction_severity(drug_id, existing.drugID)
        name = existing.drug.name if existing.drug else f"drug #{existing.drugID}"
        if severity == "Severe":
            # sp_AddPrescriptionItem rejects severe interactions outright
            raise OperationError(
                f"Severe drug interaction with {name}; prescription item rejected."
            )
        if severity:
            warnings.append(f"{severity} interaction with {name}.")

    item = PrescriptionItem(
        prescriptionID=prescription.id,
        drugID=drug_id,
        dose=dose or None,
        duration=duration or None,
        quantity=quantity,
    )
    with guarded("The database rejected this item."):
        db.session.add(item)
        db.session.flush()
        if mirror_triggers():
            _mirror_safety_alerts(item, prescription)
    alerts = PrescriptionSafetyAlert.query.filter_by(prescriptionItemID=item.id).all()
    return item, warnings, alerts


def remove_prescription_item(item):
    prescription = item.prescription
    if prescription.status != "Pending":
        raise OperationError("Only pending prescriptions can be changed.")
    with guarded("This item can't be removed (it may already have safety alerts on file)."):
        PrescriptionSafetyAlert.query.filter_by(prescriptionItemID=item.id).delete()
        db.session.delete(item)


def _apply_inventory(storage, delta):
    """trg_storagetransaction_update_inventory (demo backend only)."""
    new_level = (storage.inventory or 0) + delta
    if new_level < 0:
        raise OperationError("Insufficient inventory for this transaction.")
    storage.inventory = new_level


def dispense_prescription(prescription, storage_id):
    if prescription.status != "Pending":
        raise OperationError("Only pending prescriptions can be dispensed.")
    if not prescription.items:
        raise OperationError("Add at least one drug before dispensing.")
    storage = db.session.get(Storage, storage_id) if storage_id else None
    if storage is None:
        raise OperationError("Pick the storage location to dispense from.")

    total = sum(item.quantity or 0 for item in prescription.items)
    with guarded("Insufficient inventory for this transaction."):
        for item in prescription.items:
            db.session.add(StorageTransaction(
                drugID=item.drugID,
                storageID=storage.id,
                date=date.today(),
                type="OUT",
                quantity=item.quantity,
                reason=f"Dispense prescription #{prescription.id}",
            ))
        prescription.status = "Dispensed"
        if mirror_triggers():
            _apply_inventory(storage, -total)
    return prescription


def cancel_prescription(prescription):
    if prescription.status != "Pending":
        raise OperationError("Only pending prescriptions can be cancelled.")
    with guarded("The database rejected this change."):
        prescription.status = "Cancelled"
    return prescription


# ---------------------------------------------------------------------------
# Inventory (sp_ReceiveStock / sp_AddInventoryItem)
# ---------------------------------------------------------------------------

def record_stock_movement(storage_id, drug_id, quantity, kind, reason=None):
    if kind not in ("IN", "OUT"):
        raise OperationError("Movement must be IN or OUT.")
    if not quantity or quantity <= 0:
        raise OperationError("Quantity must be greater than zero.")
    storage = db.session.get(Storage, storage_id)
    if storage is None:
        raise OperationError("Storage location not found.")
    transaction = StorageTransaction(
        drugID=drug_id,
        storageID=storage.id,
        date=date.today(),
        type=kind,
        quantity=quantity,
        reason=reason or ("Restock" if kind == "IN" else "Manual issue"),
    )
    with guarded("Insufficient inventory for this transaction."):
        db.session.add(transaction)
        if mirror_triggers():
            _apply_inventory(storage, quantity if kind == "IN" else -quantity)
    return transaction


def add_storage(name, kind, inventory=0):
    storage = Storage(name=name, type=kind or None, inventory=inventory or 0)
    with guarded("The database rejected this storage location."):
        db.session.add(storage)
    return storage


# ---------------------------------------------------------------------------
# Financial (sp_CreateInvoice / sp_AddInvoiceItem / sp_RecordPayment)
# ---------------------------------------------------------------------------

def _recalculate_invoice(invoice):
    """trg_invoiceitem_recalculate_total (demo backend only)."""
    db.session.flush()
    total = db.session.execute(
        select(func.coalesce(func.sum(InvoiceItem.amount), 0)).where(
            InvoiceItem.invoiceID == invoice.id
        )
    ).scalar() or 0
    coverage = 0
    patient = db.session.get(Patient, invoice.patientID) if invoice.patientID else None
    if patient and patient.insurance and patient.insurance.isActive:
        coverage = patient.insurance.coveragepercent or 0
    total = round(float(total), 2)
    invoice.total_amount = total
    invoice.insuranceAmount = round(total * coverage / 100.0, 2)
    invoice.patientAmount = round(total * (1 - coverage / 100.0), 2)


def create_invoice(patient_id, admission_id=None, appointment_id=None, paymentmethod_id=None):
    if not admission_id and not appointment_id:
        raise OperationError("An invoice must reference an admission or an appointment.")
    patient = db.session.get(Patient, patient_id)
    if patient is None:
        raise OperationError("Patient not found.")
    invoice = Invoice(
        patientID=patient.nationalID,
        admissionID=admission_id or None,
        appointmentID=appointment_id or None,
        insuranceId=patient.insuranceID,
        paymentmethodID=paymentmethod_id or None,
        total_amount=0,
        status="Unpaid",
        date=date.today(),
        insuranceAmount=0,
        patientAmount=0,
        paidAmount=0,
    )
    with guarded("The database rejected this invoice."):
        db.session.add(invoice)
    return invoice


def add_invoice_item(invoice, item, kind, description, amount):
    if amount is None or amount <= 0:
        raise OperationError("Amount must be greater than zero.")
    line = InvoiceItem(
        invoiceID=invoice.id,
        item=item,
        type=kind or None,
        description=description or None,
        amount=amount,
    )
    with guarded("The database rejected this line item."):
        db.session.add(line)
        if mirror_triggers():
            _recalculate_invoice(invoice)
    return line


def remove_invoice_item(line):
    invoice = line.invoice
    with guarded("The database rejected this change."):
        db.session.delete(line)
        if mirror_triggers():
            _recalculate_invoice(invoice)


def record_payment(invoice, amount, paymentmethod_id=None, kind="Payment"):
    if amount is None or amount <= 0:
        raise OperationError("Payment amount must be greater than zero.")
    if kind not in ("Payment", "Prepayment"):
        raise OperationError("Unknown payment type.")
    payment = Payment(
        invoiceID=invoice.id,
        patientID=invoice.patientID,
        paymentmethodID=paymentmethod_id or None,
        amount=amount,
        type=kind,
        date=_now(),
    )
    with guarded("The database rejected this payment."):
        db.session.add(payment)
        if mirror_triggers():  # trg_payment_update_invoice
            invoice.paidAmount = (invoice.paidAmount or 0) + amount
            total = invoice.total_amount or 0
            if total > 0 and invoice.paidAmount >= total:
                invoice.status = "Paid"
            elif invoice.paidAmount > 0:
                invoice.status = "PartiallyPaid"
            else:
                invoice.status = "Unpaid"
    return payment


# ---------------------------------------------------------------------------
# IoT (sp_RecordDeviceLog / device assignment / thresholds / alerts)
# ---------------------------------------------------------------------------

def register_device(macaddress, kind, status="Active", installationdate=None):
    if macaddress and IoTDevice.query.filter_by(macaddress=macaddress).first():
        raise OperationError("A device with this MAC address is already registered.")
    device = IoTDevice(
        macaddress=macaddress or None,
        type=kind,
        status=status or "Active",
        installationdate=installationdate or date.today(),
    )
    with guarded("The database rejected this device."):
        db.session.add(device)
    return device


def set_device_status(device, status):
    if status not in ("Active", "Inactive", "UnderMaintenance"):
        raise OperationError("Unknown device status.")
    with guarded("The database rejected this change."):
        device.status = status
    return device


def assign_device(device, patient_id=None, admission_id=None, department_id=None, bed_id=None):
    if not any([patient_id, admission_id, department_id, bed_id]):
        raise OperationError("Pick a patient, bed or department to assign the device to.")
    if patient_id and not admission_id:
        patient = db.session.get(Patient, patient_id)
        active = patient.active_admission if patient else None
        if active:
            admission_id = active.id
            bed_id = bed_id or active.bedID
    transfer = DeviceTransfer(
        patientID=patient_id or None,
        admissionID=admission_id or None,
        departmentID=department_id or None,
        bedID=bed_id or None,
        iotdeviceID=device.id,
        assignedAt=date.today(),
    )
    with guarded("The database rejected this assignment."):
        db.session.add(transfer)
        db.session.flush()
        if mirror_triggers():  # trg_devicetransfer_close_previous
            for previous in DeviceTransfer.query.filter(
                DeviceTransfer.iotdeviceID == device.id,
                DeviceTransfer.unassignedAt.is_(None),
                DeviceTransfer.id != transfer.id,
            ):
                previous.unassignedAt = transfer.assignedAt
    return transfer


def unassign_device(device):
    with guarded("The database rejected this change."):
        for transfer in DeviceTransfer.query.filter(
            DeviceTransfer.iotdeviceID == device.id,
            DeviceTransfer.unassignedAt.is_(None),
        ):
            transfer.unassignedAt = date.today()
    return device


def _mirror_iot_alert(log):
    """trg_iotlog_alert: patient-specific threshold first, then global."""
    assignment = (
        DeviceTransfer.query.filter(
            DeviceTransfer.iotdeviceID == log.deviceID,
            DeviceTransfer.unassignedAt.is_(None),
        )
        .order_by(DeviceTransfer.assignedAt.desc())
        .first()
    )
    patient_id = assignment.patientID if assignment else None
    candidates = [
        t for t in AlertThreshold.query.filter_by(measurementType=log.type).all()
        if (patient_id and t.patientID == patient_id) or t.isGlobal
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda t: 0 if (patient_id and t.patientID == patient_id) else 1)
    chosen = candidates[0]
    too_low = chosen.minValue is not None and log.value < chosen.minValue
    too_high = chosen.maxValue is not None and log.value > chosen.maxValue
    if not (too_low or too_high):
        return None
    alert = Alert(
        logID=log.id,
        alertThresholdID=chosen.id,
        severity=chosen.severity,
        status="Unreviewed",
        createdtime=log.timestamp or _now(),
    )
    db.session.add(alert)
    return alert


def record_device_log(device, kind, value, unit=None, timestamp=None):
    if value is None:
        raise OperationError("Enter a reading value.")
    log = Log(
        deviceID=device.id,
        timestamp=timestamp or _now(),
        type=kind,
        value=value,
        unit=unit or None,
    )
    with guarded("The database rejected this reading."):
        db.session.add(log)
        db.session.flush()
        if mirror_triggers():
            _mirror_iot_alert(log)
    alert = Alert.query.filter_by(logID=log.id).first()
    return log, alert


def acknowledge_alert(alert, employee_id=None):
    if alert.status == "Resolved":
        raise OperationError("This alert is already resolved.")
    with guarded("The database rejected this change."):
        alert.status = "ConfirmedByNurse"
        alert.acknowledgedbyemployeeID = employee_id or alert.acknowledgedbyemployeeID
    return alert


def resolve_alert(alert, employee_id=None):
    with guarded("The database rejected this change."):
        alert.status = "Resolved"
        alert.resolvedtime = _now()
        if employee_id and not alert.acknowledgedbyemployeeID:
            alert.acknowledgedbyemployeeID = employee_id
    return alert


def create_threshold(measurement, min_value, max_value, severity, patient_id=None, employee_id=None):
    if min_value is not None and max_value is not None and max_value < min_value:
        raise OperationError("Maximum must be greater than or equal to the minimum.")
    if severity not in ("Normal", "Moderate", "Critical"):
        raise OperationError("Unknown severity.")
    threshold = AlertThreshold(
        measurementType=measurement,
        minValue=min_value,
        maxValue=max_value,
        severity=severity,
        isGlobal=not bool(patient_id),
        patientID=patient_id or None,
        employeeID=employee_id or None,
        createdate=date.today(),
    )
    with guarded("The database rejected this threshold."):
        db.session.add(threshold)
    return threshold


def delete_threshold(threshold):
    if threshold.alerts:
        raise OperationError("This threshold has already raised alerts and is kept for the audit trail.")
    with guarded("The database rejected this change."):
        db.session.delete(threshold)


# ---------------------------------------------------------------------------
# Surgery & OR (sp_StartSurgery / sp_CompleteSurgery) — Phase 2 §4
# ---------------------------------------------------------------------------

def start_surgery(surgery):
    if surgery.status != "Scheduled":
        raise OperationError("Only scheduled surgeries can be started.")
    room = surgery.operating_room
    if room and room.status != "Free":
        raise OperationError("Operating room is not currently free.")
    with guarded("The database rejected this change."):
        surgery.actualStart = _now()
        surgery.status = "InProgress"
        if mirror_triggers() and room:  # trg_surgeryrecord_or_status
            room.status = "Occupied"
    return surgery


def complete_surgery(surgery):
    if surgery.status != "InProgress":
        raise OperationError("Only surgeries in progress can be completed.")
    with guarded("The database rejected this change."):
        surgery.actualEnd = max(_now(), surgery.actualStart or _now())
        surgery.status = "Completed"
        if mirror_triggers() and surgery.operating_room:
            surgery.operating_room.status = "Free"
    return surgery


def cancel_surgery(surgery):
    if surgery.status in ("Completed", "Cancelled"):
        raise OperationError("This surgery is already closed.")
    with guarded("The database rejected this change."):
        surgery.status = "Cancelled"
        if mirror_triggers() and surgery.operating_room and surgery.operating_room.status == "Occupied":
            surgery.operating_room.status = "Free"
    return surgery


# ---------------------------------------------------------------------------
# Staff shifts
# ---------------------------------------------------------------------------

def create_shift(shift_date, start_time, end_time, shift_type):
    shift = Shift(shiftDate=shift_date, startTime=start_time, endTime=end_time, shiftType=shift_type)
    with guarded("The database rejected this shift."):
        db.session.add(shift)
    return shift


def assign_shift(employee_id, shift_id):
    exists = EmployeeShift.query.filter_by(employeeID=employee_id, shiftID=shift_id).first()
    if exists:
        raise OperationError("This employee is already on that shift.")
    assignment = EmployeeShift(employeeID=employee_id, shiftID=shift_id)
    with guarded("The database rejected this assignment."):
        db.session.add(assignment)
    return assignment


def remove_shift_assignment(assignment):
    with guarded("The database rejected this change."):
        db.session.delete(assignment)


# ---------------------------------------------------------------------------
# Accounts (security_login_system.sql)
# ---------------------------------------------------------------------------

STAFF_ROLES = ("Doctor", "Nurse", "Pharmacist", "LabTech", "Reception", "Manager")
ALL_ROLES = STAFF_ROLES + ("Patient",)


def hash_password(password, salt):
    """Byte-for-byte the same as the T-SQL used by sp_RegisterEmployeeLogin:
    HASHBYTES('SHA2_256', CONVERT(nvarchar(36), @salt) + @password)
    — nvarchar is UTF-16LE and SQL Server prints GUIDs in upper case."""
    material = str(salt).upper() + (password or "")
    return hashlib.sha256(material.encode("utf-16-le")).digest()


def verify_password(account, password):
    if account is None or account.passwordHash is None or account.passwordSalt is None:
        return False
    expected = bytes(account.passwordHash)
    return hmac.compare_digest(expected, hash_password(password, account.passwordSalt))


def authenticate(username, password):
    """sp_Login, evaluated in the app tier. Returns (account, error_message)."""
    account = UserAccount.query.filter_by(username=(username or "").strip()).first()
    if account is None:
        return None, "Username not found."
    if account.isActive is False:
        return None, "This account has been deactivated."
    if not verify_password(account, password):
        return None, "Incorrect password."
    account.lastLoginAt = _now()
    db.session.commit()
    return account, None


def _validate_staff_role(employee_id, role):
    """Same checks as sp_RegisterEmployeeLogin."""
    employee = db.session.get(Employee, employee_id) if employee_id else None
    if employee is None:
        raise OperationError("Employee with this ID not found.")
    if role == "Doctor" and not db.session.get(Doctor, employee_id):
        raise OperationError("This employee is not registered as a doctor; Doctor role is invalid.")
    if role == "Nurse" and not db.session.get(Nurse, employee_id):
        raise OperationError("This employee is not registered as a nurse; Nurse role is invalid.")
    if role in ("Pharmacist", "LabTech", "Reception", "Manager"):
        admin = db.session.get(AdminStaff, employee_id)
        expected = "lab_tech" if role == "LabTech" else role.lower()
        if admin is None or (admin.role or "").lower() != expected:
            raise OperationError(
                "Selected role does not match the employee role registered in adminstaff."
            )


def create_account(username, password, role, employee_id=None, patient_id=None):
    username = (username or "").strip()
    if not username or not password:
        raise OperationError("Username and password are required.")
    if len(password) < 6:
        raise OperationError("Use a password of at least 6 characters.")
    if role not in ALL_ROLES:
        raise OperationError("Unknown role.")
    if UserAccount.query.filter_by(username=username).first():
        raise OperationError("This username is already taken.")
    if role == "Patient":
        if not patient_id or not db.session.get(Patient, patient_id):
            raise OperationError("Patient with this national ID not found.")
        employee_id = None
    else:
        _validate_staff_role(employee_id, role)
        patient_id = None

    salt = str(uuid.uuid4()).upper()
    account = UserAccount(
        username=username,
        passwordHash=hash_password(password, salt),
        passwordSalt=salt,
        role=role,
        patientID=patient_id,
        employeeID=employee_id,
        isActive=True,
        createdAt=_now(),
    )
    with guarded("The database rejected this account."):
        db.session.add(account)
    return account


def set_password(account, new_password):
    if not new_password or len(new_password) < 6:
        raise OperationError("Use a password of at least 6 characters.")
    salt = str(uuid.uuid4()).upper()
    with guarded("The database rejected this change."):
        account.passwordSalt = salt
        account.passwordHash = hash_password(new_password, salt)
    return account


def change_password(account, old_password, new_password):
    """sp_ChangePassword."""
    if not verify_password(account, old_password):
        raise OperationError("Incorrect current password.")
    return set_password(account, new_password)


def toggle_account(account):
    with guarded("The database rejected this change."):
        account.isActive = not bool(account.isActive)
    return account


# ---------------------------------------------------------------------------
# Reporting snapshot (sp_RefreshDailyDepartmentStats) — Phase 2 §6
# ---------------------------------------------------------------------------

def refresh_daily_department_stats(stat_date=None, commit=True):
    """Rebuild dailydepartmentstats for one day. Same rules as the stored
    procedure: bed figures are a snapshot of current bed status, flows
    (admissions, discharges, appointments, wait time) are for `stat_date`."""
    stat_date = stat_date or date.today()
    DailyDepartmentStats.query.filter(DailyDepartmentStats.statDate == stat_date).delete()

    for dept in Department.query.order_by(Department.id).all():
        beds = Bed.query.filter(Bed.departmentID == dept.id).all()
        bed_ids = [b.id for b in beds]
        occupied = sum(1 for b in beds if b.status == "Occupied")
        new_admissions = discharges = 0
        if bed_ids:
            new_admissions = Admission.query.filter(
                Admission.bedID.in_(bed_ids), Admission.entrydate == stat_date
            ).count()
            discharges = Admission.query.filter(
                Admission.bedID.in_(bed_ids), Admission.exitdate == stat_date
            ).count()
        day_appointments = Appointment.query.filter(
            Appointment.departmentID == dept.id, Appointment.date == stat_date
        ).all()
        waits = [a.wait_minutes for a in day_appointments if a.wait_minutes is not None]
        db.session.add(DailyDepartmentStats(
            statDate=stat_date,
            departmentID=dept.id,
            totalBeds=len(beds),
            occupiedBeds=occupied,
            occupancyPercent=round(100.0 * occupied / len(beds), 2) if beds else None,
            newAdmissions=new_admissions,
            discharges=discharges,
            appointmentsCount=len(day_appointments),
            avgWaitMinutes=round(sum(waits) / len(waits), 1) if waits else None,
        ))
    if commit:
        db.session.commit()
