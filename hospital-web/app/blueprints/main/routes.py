"""Cross-cutting endpoints: health check, global search, notification centre."""
from flask import abort, g, jsonify, render_template, request, url_for

from app.blueprints.main import bp
from app.extensions import db
from app.models import Drug, Employee, IoTDevice, Patient
from app.services import analytics
from app.services.backend import backend_label


@bp.route("/health")
def health():
    try:
        db.session.execute(db.select(1))
        database = "up"
    except Exception:  # pragma: no cover - surfaced to the probe
        database = "down"
    return jsonify(status="ok" if database == "up" else "degraded", database=database, backend=backend_label())


def _search(term, limit=6):
    like = f"%{term}%"
    groups = []

    if g.user.can("patients"):
        patients = (
            Patient.query.filter(
                db.or_(Patient.name.ilike(like), Patient.nationalID.ilike(like), Patient.phone.ilike(like))
            )
            .order_by(Patient.name)
            .limit(limit)
            .all()
        )
        groups.append({
            "title": "Patients",
            "items": [
                {
                    "title": p.name,
                    "meta": f"{p.nationalID} · {p.age if p.age is not None else '—'} y · {p.gender or ''}",
                    "url": url_for("patients.detail", national_id=p.nationalID),
                    "icon": "user",
                }
                for p in patients
            ],
        })

    staff = Employee.query.filter(Employee.name.ilike(like)).order_by(Employee.name).limit(limit).all()
    groups.append({
        "title": "Staff",
        "items": [
            {
                "title": e.name,
                "meta": f"{e.subtype_label} · {e.department.name if e.department else '—'}",
                "url": url_for("staff.detail", employee_id=e.id),
                "icon": "users",
            }
            for e in staff
        ],
    })

    if g.user.can("pharmacy"):
        drugs = Drug.query.filter(db.or_(Drug.name.ilike(like), Drug.type.ilike(like))).order_by(Drug.name).limit(limit).all()
        groups.append({
            "title": "Drugs",
            "items": [
                {"title": d.name, "meta": d.type or "", "url": url_for("pharmacy.drugs", q=d.name), "icon": "pill"}
                for d in drugs
            ],
        })

    if g.user.can("iot"):
        devices = (
            IoTDevice.query.filter(db.or_(IoTDevice.type.ilike(like), IoTDevice.macaddress.ilike(like)))
            .order_by(IoTDevice.id)
            .limit(limit)
            .all()
        )
        groups.append({
            "title": "Devices",
            "items": [
                {
                    "title": f"{d.type} #{d.id}",
                    "meta": f"{d.macaddress or ''} · {d.status or ''}",
                    "url": url_for("iot.device_detail", device_id=d.id),
                    "icon": "cpu",
                }
                for d in devices
            ],
        })
    return [group for group in groups if group["items"]]


@bp.route("/api/search")
def api_search():
    if not g.user.is_staff:
        abort(403)
    term = request.args.get("q", "").strip()
    if len(term) < 2:
        return jsonify(groups=[])
    return jsonify(groups=_search(term))


@bp.route("/search")
def search():
    if not g.user.is_staff:
        abort(403)
    term = request.args.get("q", "").strip()
    groups = _search(term, limit=25) if len(term) >= 2 else []
    return render_template("main/search.html", term=term, groups=groups)


@bp.route("/api/notifications")
def api_notifications():
    if not g.user.is_staff:
        return jsonify(total=0, items=[])
    counts = analytics.open_alert_counts()
    items = []
    for entry in analytics.notification_feed(limit=10):
        endpoint, values = entry["endpoint"]
        items.append({
            "kind": entry["kind"],
            "severity": entry["severity"],
            "title": entry["title"],
            "meta": entry["meta"],
            "when": entry["when"].strftime("%d %b · %H:%M") if entry["when"] else "",
            "url": url_for(endpoint, **values),
        })
    return jsonify(total=counts["total"], counts=counts, items=items)
