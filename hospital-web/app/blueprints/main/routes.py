"""Health check and the global search page."""
from flask import abort, g, jsonify, render_template, request, url_for
from sqlalchemy.orm import joinedload

from app.blueprints.main import bp
from app.extensions import db
from app.models import Drug, Employee, IoTDevice, Patient
from app.services.backend import backend_label


@bp.route("/health")
def health():
    try:
        db.session.execute(db.select(1))
        database = "up"
    except Exception:
        database = "down"
    return jsonify(status="ok" if database == "up" else "degraded", database=database, backend=backend_label())


@bp.route("/search")
def search():
    if not g.user.is_staff:
        abort(403)
    term = request.args.get("q", "").strip()
    groups = []
    if len(term) >= 2:
        like = f"%{term}%"
        if g.user.can("patients"):
            patients = (
                Patient.query.filter(db.or_(Patient.name.ilike(like), Patient.nationalID.ilike(like),
                                            Patient.phone.ilike(like)))
                .order_by(Patient.name).limit(25).all()
            )
            groups.append(("Patients", [
                (p.name, f"{p.nationalID}, {p.gender or 'gender not set'}, {p.age if p.age is not None else '?'} years",
                 url_for("patients.detail", national_id=p.nationalID))
                for p in patients
            ]))
        staff = (
            Employee.query.options(joinedload(Employee.department))
            .filter(Employee.name.ilike(like)).order_by(Employee.name).limit(25).all()
        )
        groups.append(("Staff", [
            (e.name, e.department.name if e.department else "", url_for("staff.detail", employee_id=e.id))
            for e in staff
        ]))
        if g.user.can("pharmacy"):
            drugs = Drug.query.filter(db.or_(Drug.name.ilike(like), Drug.type.ilike(like))).order_by(Drug.name).limit(25).all()
            groups.append(("Drugs", [(d.name, d.type or "", url_for("pharmacy.drugs", q=d.name)) for d in drugs]))
        if g.user.can("iot"):
            devices = (
                IoTDevice.query.filter(db.or_(IoTDevice.type.ilike(like), IoTDevice.macaddress.ilike(like)))
                .order_by(IoTDevice.id).limit(25).all()
            )
            groups.append(("Devices", [
                (f"{d.type} #{d.id}", d.macaddress or "", url_for("iot.device_detail", device_id=d.id)) for d in devices
            ]))
    groups = [(title, rows) for title, rows in groups if rows]
    return render_template("main/search.html", term=term, groups=groups)
