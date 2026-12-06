"""
Template helpers: Jinja filters and globals used across the UI.

The colour vocabulary is borrowed from bedside patient monitors — the same
green / amber / red a nurse already reads at a glance means the same thing
everywhere status appears (beds, alerts, lab results, invoices, OR status).
"""
import hashlib
from datetime import date, datetime, time

STATUS_TONES = {
    # beds / rooms / devices
    "free": "good", "reserved": "warn", "occupied": "critical",
    "undermaintenance": "warn", "active": "good", "inactive": "muted",
    # appointments
    "scheduled": "info", "rescheduled": "violet", "completed": "good", "cancelled": "muted",
    "booked": "info", "waiting": "warn", "in-visit": "cyan", "done": "good",
    # alerts & severities
    "unreviewed": "critical", "confirmedbynurse": "warn", "resolved": "good",
    "critical": "critical", "moderate": "warn", "normal": "good",
    "severe": "critical", "minor": "info", "mild": "info",
    # lab / pharmacy / surgery workflow
    "requested": "info", "inprogress": "cyan", "pending": "warn", "dispensed": "good",
    # billing
    "unpaid": "critical", "partiallypaid": "warn", "paid": "good",
    # phase 2 clinical tracking
    "improving": "good", "stable": "info", "worsening": "critical",
    "recovered": "good", "improved": "good", "unchanged": "warn",
    "worsened": "critical", "relapsed": "critical", "deceased": "critical", "referredout": "violet",
    # lab flags
    "high": "critical", "low": "critical",
    # misc
    "in": "good", "out": "warn", "empty": "critical", "ok": "good",
}

STATUS_LABELS = {
    "ConfirmedByNurse": "Confirmed",
    "PartiallyPaid": "Partially paid",
    "UnderMaintenance": "Maintenance",
    "InProgress": "In progress",
    "InPerson": "In person",
    "ReferredOut": "Referred out",
}


def tone(value):
    key = str(value or "").replace(" ", "").replace("_", "").lower()
    return STATUS_TONES.get(key, "muted")


def status_label(value):
    if value is None or value == "":
        return "—"
    return STATUS_LABELS.get(str(value), str(value))


def initials(name):
    parts = [p for p in str(name or "").replace("Dr.", "").split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def hue(seed):
    digest = hashlib.md5(str(seed or "").encode("utf-8")).hexdigest()
    return int(digest[:6], 16) % 360


def money(value, decimals=0):
    if value is None:
        return "—"
    try:
        return f"{float(value):,.{decimals}f}"
    except (TypeError, ValueError):
        return str(value)


def fmt_date(value, pattern="%d %b %Y"):
    if not value:
        return "—"
    if isinstance(value, (date, datetime)):
        return value.strftime(pattern)
    return str(value)


def fmt_datetime(value, pattern="%d %b %Y · %H:%M"):
    if not value:
        return "—"
    if isinstance(value, datetime):
        return value.strftime(pattern)
    if isinstance(value, date):
        return value.strftime("%d %b %Y")
    return str(value)


def fmt_time(value):
    if not value:
        return "—"
    if isinstance(value, (time, datetime)):
        return value.strftime("%H:%M")
    return str(value)[:5]


def ago(value):
    if not value:
        return "—"
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, datetime.min.time())
    seconds = (datetime.now() - value).total_seconds()
    future = seconds < 0
    seconds = abs(seconds)
    if seconds < 60:
        text = "just now" if not future else "in a moment"
        return text
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            amount = int(seconds // size)
            return f"in {amount}{unit}" if future else f"{amount}{unit} ago"
    return "—"


def number(value, digits=1):
    if value is None:
        return "—"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:.{digits}f}"
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


def register(app):
    app.add_template_filter(tone, "tone")
    app.add_template_filter(status_label, "status_label")
    app.add_template_filter(initials, "initials")
    app.add_template_filter(hue, "hue")
    app.add_template_filter(money, "money")
    app.add_template_filter(fmt_date, "d")
    app.add_template_filter(fmt_datetime, "dt")
    app.add_template_filter(fmt_time, "hm")
    app.add_template_filter(ago, "ago")
    app.add_template_filter(number, "num")
