"""Prescription safety alerts (drug interactions and allergies)."""
from datetime import datetime

from flask import flash, g, render_template, request
from sqlalchemy.orm import joinedload

from app.blueprints.common import redirect_back
from app.blueprints.safety import bp
from app.extensions import db
from app.models import Employee, Prescription, PrescriptionItem, PrescriptionSafetyAlert


@bp.route("/")
def index():
    """vw_PendingSafetyAlerts - auto-logged by trg_prescriptionitem_safety_check."""
    status_filter = request.args.get("status", "open")
    query = PrescriptionSafetyAlert.query.options(
        joinedload(PrescriptionSafetyAlert.related_drug),
        joinedload(PrescriptionSafetyAlert.acknowledged_by),
        joinedload(PrescriptionSafetyAlert.item).options(
            joinedload(PrescriptionItem.drug),
            joinedload(PrescriptionItem.prescription).options(
                joinedload(Prescription.patient), joinedload(Prescription.employee)
            ),
        ),
    )
    if status_filter == "open":
        query = query.filter(PrescriptionSafetyAlert.acknowledgedAt.is_(None))
    alerts = query.order_by(PrescriptionSafetyAlert.createdAt.desc()).all()
    counts = {
        "open": PrescriptionSafetyAlert.query.filter(PrescriptionSafetyAlert.acknowledgedAt.is_(None)).count(),
        "all": PrescriptionSafetyAlert.query.count(),
        "severe": PrescriptionSafetyAlert.query.filter(
            PrescriptionSafetyAlert.acknowledgedAt.is_(None), PrescriptionSafetyAlert.severity == "Severe"
        ).count(),
    }
    return render_template(
        "safety/index.html",
        alerts=alerts,
        status_filter=status_filter,
        employees=Employee.query.order_by(Employee.name).all(),
        counts=counts,
    )


@bp.route("/<int:alert_id>/acknowledge", methods=["POST"])
def acknowledge(alert_id):
    alert = db.get_or_404(PrescriptionSafetyAlert, alert_id)
    employee_id = request.form.get("employeeID", type=int) or (g.user.employee_id if g.user else None)
    alert.acknowledgedbyemployeeID = employee_id or None
    alert.acknowledgedAt = datetime.now().replace(microsecond=0)
    db.session.commit()
    flash(f"Warning #{alert.id} marked as reviewed.", "success")
    return redirect_back("safety.index")
