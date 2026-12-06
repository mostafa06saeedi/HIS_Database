"""Phase 2 §4 — operating rooms and surgery scheduling."""
from datetime import datetime, timedelta

from flask import flash, redirect, render_template, request, url_for

from app.blueprints.common import active_admission_choices, patient_choices, redirect_back, surgeon_choices
from app.blueprints.surgery import bp
from app.blueprints.surgery.forms import ScheduleSurgeryForm
from app.extensions import db
from app.models import OperatingRoom, SurgeryRecord
from app.services import ops


@bp.route("/")
def index():
    """vw_OperatingRoomStatus + chronological surgery list."""
    rooms = OperatingRoom.query.order_by(OperatingRoom.id).all()
    live = {s.operatingRoomID: s for s in SurgeryRecord.query.filter(SurgeryRecord.status == "InProgress")}
    next_up = {}
    for surgery in SurgeryRecord.query.filter(SurgeryRecord.status == "Scheduled").order_by(SurgeryRecord.scheduledStart):
        next_up.setdefault(surgery.operatingRoomID, surgery)
    board = [{"room": r, "surgery": live.get(r.id), "next": next_up.get(r.id)} for r in rooms]

    status_filter = request.args.get("status", "upcoming")
    query = SurgeryRecord.query
    if status_filter == "upcoming":
        query = query.filter(SurgeryRecord.status.in_(["Scheduled", "InProgress"])).order_by(SurgeryRecord.scheduledStart)
    else:
        query = query.order_by(SurgeryRecord.scheduledStart.desc())
    surgeries = query.all()

    completed = SurgeryRecord.query.filter(SurgeryRecord.status == "Completed").all()
    durations = [s.duration_minutes for s in completed if s.duration_minutes is not None]
    since = datetime.now() - timedelta(days=30)
    utilization = []
    for room in rooms:
        minutes = sum(
            s.duration_minutes or 0
            for s in room.surgeries
            if s.actualStart and s.actualEnd and s.actualStart >= since
        )
        utilization.append({"room": room, "percent": round(100.0 * minutes / (30 * 24 * 60), 1)})
    return render_template(
        "surgery/index.html",
        board=board,
        surgeries=surgeries,
        status_filter=status_filter,
        stats={
            "completed": len(completed),
            "avg_duration": round(sum(durations) / len(durations)) if durations else None,
            "scheduled": SurgeryRecord.query.filter(SurgeryRecord.status == "Scheduled").count(),
            "live": len(live),
        },
        utilization=utilization,
    )


@bp.route("/new", methods=["GET", "POST"])
def schedule():
    form = ScheduleSurgeryForm()
    form.operatingRoomID.choices = [
        (r.id, f"{r.roomNumber or r.id} · {r.department.name if r.department else '—'} ({r.status})")
        for r in OperatingRoom.query.order_by(OperatingRoom.id).all()
    ]
    form.patientID.choices = patient_choices(blank="— select patient —")
    form.admissionID.choices = active_admission_choices(blank="— none —")
    form.surgeonID.choices = surgeon_choices(blank="— unassigned —")
    if request.method == "GET":
        form.scheduledStart.data = (datetime.now() + timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0)
        if request.args.get("patient"):
            form.patientID.data = request.args["patient"]
        if request.args.get("admission", type=int):
            form.admissionID.data = request.args.get("admission", type=int)

    if form.validate_on_submit():
        surgery = SurgeryRecord(
            operatingRoomID=form.operatingRoomID.data,
            patientID=form.patientID.data,
            admissionID=form.admissionID.data or None,
            surgeonID=form.surgeonID.data or None,
            procedureName=form.procedureName.data or None,
            scheduledStart=form.scheduledStart.data,
            status="Scheduled",
        )
        db.session.add(surgery)
        db.session.commit()
        flash("Surgery scheduled.", "success")
        return redirect(url_for("surgery.index"))
    return render_template("surgery/schedule.html", form=form)


def _transition(surgery_id, operation, message):
    surgery = db.get_or_404(SurgeryRecord, surgery_id)
    try:
        operation(surgery)
    except ops.OperationError as exc:
        flash(str(exc), "error")
    else:
        flash(message.format(id=surgery.id), "success")
    return redirect_back("surgery.index")


@bp.route("/<int:surgery_id>/start", methods=["POST"])
def start(surgery_id):
    """sp_StartSurgery — the OR must be Free; trg_surgeryrecord_or_status occupies it."""
    return _transition(surgery_id, ops.start_surgery, "Surgery #{id} started.")


@bp.route("/<int:surgery_id>/complete", methods=["POST"])
def complete(surgery_id):
    """sp_CompleteSurgery — frees the OR again."""
    return _transition(surgery_id, ops.complete_surgery, "Surgery #{id} completed.")


@bp.route("/<int:surgery_id>/cancel", methods=["POST"])
def cancel(surgery_id):
    return _transition(surgery_id, ops.cancel_surgery, "Surgery #{id} cancelled.")
