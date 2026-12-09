from flask import g, redirect, render_template, url_for

from app.blueprints.dashboard import bp
from app.services import analytics


@bp.route("/")
def index():
    if g.user is not None and g.user.is_patient:
        return redirect(url_for("portal.index"))
    return render_template(
        "dashboard/index.html",
        numbers=analytics.dashboard_numbers(),
        trend=analytics.admissions_trend(30),
        alerts=analytics.open_alerts(8),
        appointments=analytics.todays_appointments(10),
        occupancy=analytics.department_occupancy(),
        vitals=analytics.latest_vitals(6),
        surgeries=analytics.upcoming_surgeries(5),
    )
