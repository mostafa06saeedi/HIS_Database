"""Command Center — the live hospital overview."""
from flask import g, jsonify, redirect, render_template, url_for

from app.blueprints.dashboard import bp
from app.services import analytics


@bp.route("/")
def index():
    if g.user is not None and g.user.is_patient:
        return redirect(url_for("portal.index"))

    kpis = analytics.kpis()
    admissions = analytics.admissions_trend(30)
    outlook = analytics.appointments_outlook(6, 7)
    revenue = analytics.revenue_trend(14)
    occupancy = analytics.department_occupancy()

    charts = {
        "admissions": {
            "type": "line",
            "labels": admissions["labels"],
            "datasets": [
                {"label": "Admissions", "data": admissions["admissions"], "tone": "cyan", "fill": True},
                {"label": "Discharges", "data": admissions["discharges"], "tone": "violet", "fill": True},
            ],
        },
        "occupancy": {
            "type": "bar",
            "stacked": True,
            "horizontal": True,
            "labels": [d["name"] for d in occupancy],
            "datasets": [
                {"label": "Occupied", "data": [d["Occupied"] for d in occupancy], "tone": "critical"},
                {"label": "Reserved", "data": [d["Reserved"] for d in occupancy], "tone": "warn"},
                {"label": "Free", "data": [d["Free"] for d in occupancy], "tone": "good"},
            ],
        },
        "appointments": {
            "type": "bar",
            "stacked": True,
            "labels": outlook["labels"],
            "highlight": outlook["today_index"],
            "datasets": [
                {"label": "Completed", "data": outlook["series"].get("Completed", []), "tone": "good"},
                {"label": "Scheduled", "data": outlook["series"].get("Scheduled", []), "tone": "cyan"},
                {"label": "Rescheduled", "data": outlook["series"].get("Rescheduled", []), "tone": "violet"},
                {"label": "Cancelled", "data": outlook["series"].get("Cancelled", []), "tone": "muted"},
            ],
        },
        "alerts": {
            "type": "doughnut",
            "labels": ["Critical", "Moderate", "Normal", "Lab", "Rx safety"],
            "datasets": [{
                "label": "Open alerts",
                "data": [
                    kpis["alerts"]["iot_by_severity"]["Critical"],
                    kpis["alerts"]["iot_by_severity"]["Moderate"],
                    kpis["alerts"]["iot_by_severity"]["Normal"],
                    kpis["alerts"]["lab"],
                    kpis["alerts"]["safety"],
                ],
                "tones": ["critical", "warn", "good", "violet", "cyan"],
            }],
        },
        "revenue": {
            "type": "line",
            "labels": revenue["labels"],
            "datasets": [{"label": "Collected", "data": revenue["values"], "tone": "good", "fill": True}],
        },
    }

    return render_template(
        "dashboard/index.html",
        kpis=kpis,
        charts=charts,
        board=analytics.bed_board(),
        occupancy=occupancy,
        monitors=analytics.monitored_patients(4),
        todays_appointments=analytics.todays_appointments(8),
        surgeries=analytics.upcoming_surgeries(5),
        activity=analytics.recent_activity(10),
        feed=analytics.notification_feed(6),
    )


@bp.route("/api/live")
def live():
    """Lightweight polling endpoint for the dashboard's live counters."""
    kpis = analytics.kpis()
    return jsonify(
        beds=kpis["beds"],
        alerts=kpis["alerts"],
        active_admissions=kpis["active_admissions"],
        appointments_today=kpis["appointments_today"],
        appointments_waiting=kpis["appointments_waiting"],
        pending_prescriptions=kpis["pending_prescriptions"],
        surgeries_live=kpis["surgeries_live"],
    )
