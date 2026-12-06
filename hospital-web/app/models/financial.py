"""
Module 8 — Financial
Mirrors: paymentmethod, invoice, invoiceitem, payment

`payment` is a real payment/prepayment ledger, separate from `invoice`
(the bill) and `invoiceitem` (its line items).
trg_invoiceitem_recalculate_total and trg_payment_update_invoice keep
invoice.total_amount / insuranceAmount / patientAmount / paidAmount /
status in sync at the database level.
"""
from app.extensions import db


class PaymentMethod(db.Model):
    __tablename__ = "paymentmethod"

    id = db.Column(db.Integer, primary_key=True)
    type = db.Column(db.String(255))


class Invoice(db.Model):
    __tablename__ = "invoice"

    id = db.Column(db.Integer, primary_key=True)
    patientID = db.Column(db.String(255), db.ForeignKey("patient.nationalID"))
    admissionID = db.Column(db.Integer, db.ForeignKey("admission.id"))
    appointmentID = db.Column(db.Integer, db.ForeignKey("appointment.id"))
    insuranceId = db.Column(db.Integer, db.ForeignKey("insurance.id"))
    paymentmethodID = db.Column(db.Integer, db.ForeignKey("paymentmethod.id"))
    total_amount = db.Column(db.Float)
    status = db.Column(db.String(255))   # 'Unpaid' | 'PartiallyPaid' | 'Paid'
    date = db.Column(db.Date)
    insuranceAmount = db.Column(db.Float)   # maintained by trg_invoiceitem_recalculate_total
    patientAmount = db.Column(db.Float)     # maintained by trg_invoiceitem_recalculate_total
    paidAmount = db.Column(db.Float)        # maintained by trg_payment_update_invoice

    patient = db.relationship("Patient")
    admission = db.relationship("Admission")
    appointment = db.relationship("Appointment")
    insurance = db.relationship("Insurance")
    payment_method = db.relationship("PaymentMethod")
    items = db.relationship("InvoiceItem", back_populates="invoice")
    payments = db.relationship("Payment", back_populates="invoice")

    @property
    def remaining_balance(self):
        if self.patientAmount is None:
            return None
        return max(self.patientAmount - (self.paidAmount or 0), 0)

    @property
    def paid_percent(self):
        if not self.total_amount:
            return 0
        return min(100, round(100.0 * (self.paidAmount or 0) / self.total_amount))


class InvoiceItem(db.Model):
    __tablename__ = "invoiceitem"
    __table_args__ = {"implicit_returning": False}  # trg_invoiceitem_recalculate_total

    id = db.Column(db.Integer, primary_key=True)
    invoiceID = db.Column(db.Integer, db.ForeignKey("invoice.id"))
    item = db.Column(db.String(255))
    type = db.Column(db.String(255))
    description = db.Column(db.String(255))
    amount = db.Column(db.Float)

    invoice = db.relationship("Invoice", back_populates="items")


class Payment(db.Model):
    __tablename__ = "payment"
    __table_args__ = {"implicit_returning": False}  # trg_payment_update_invoice

    id = db.Column(db.Integer, primary_key=True)
    invoiceID = db.Column(db.Integer, db.ForeignKey("invoice.id"))
    patientID = db.Column(db.String(255), db.ForeignKey("patient.nationalID"))
    paymentmethodID = db.Column(db.Integer, db.ForeignKey("paymentmethod.id"))
    amount = db.Column(db.Float)
    type = db.Column(db.String(50))   # 'Prepayment' | 'Payment'
    date = db.Column(db.DateTime)

    invoice = db.relationship("Invoice", back_populates="payments")
    patient = db.relationship("Patient")
    payment_method = db.relationship("PaymentMethod")
