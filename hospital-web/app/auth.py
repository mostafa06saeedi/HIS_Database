"""
Authentication & role-based access for the console.

Credentials live in [UserAccount] exactly as security_login_system.sql
writes them (salted SHA2_256 over an nvarchar string), so every account
created by sp_RegisterEmployeeLogin / sp_RegisterPatientLogin - including
the seeded demo accounts in sample.sql - can sign in here, and accounts
created here work with sp_Login.

Access is decided per blueprint, mirroring the database roles
(role_Doctor, role_Nurse, role_Pharmacist, ...).
"""
from dataclasses import dataclass
from functools import wraps

from flask import abort, current_app, g, redirect, request, session, url_for

from app.extensions import db

STAFF = {"Manager", "Doctor", "Nurse", "Pharmacist", "LabTech", "Reception"}

ACCESS = {
    "dashboard": STAFF,
    "search": STAFF,
    "patients": {"Manager", "Doctor", "Nurse", "Reception", "Pharmacist"},
    "appointments": {"Manager", "Doctor", "Nurse", "Reception"},
    "admissions": {"Manager", "Doctor", "Nurse", "Reception"},
    "lab": {"Manager", "Doctor", "Nurse", "LabTech"},
    "pharmacy": {"Manager", "Doctor", "Pharmacist"},
    "inventory": {"Manager", "Pharmacist"},
    "financial": {"Manager", "Reception"},
    "staff": STAFF,
    "iot": {"Manager", "Doctor", "Nurse"},
    "followups": {"Manager", "Doctor", "Nurse"},
    "surgery": {"Manager", "Doctor", "Nurse"},
    "safety": {"Manager", "Doctor", "Pharmacist"},
    "reports": {"Manager", "Doctor"},
    "users": {"Manager"},
    "portal": {"Patient"},
}

PUBLIC_ENDPOINTS = {"static", "auth.login", "auth.logout", "main.health"}

ROLE_HOME = {
    "Patient": "portal.index",
}

ROLE_STYLE = {
    "Manager": "violet",
    "Doctor": "info",
    "Nurse": "good",
    "Pharmacist": "warn",
    "LabTech": "cyan",
    "Reception": "muted",
    "Patient": "info",
}


@dataclass
class CurrentUser:
    id: int
    username: str
    role: str
    display_name: str
    employee_id: int = None
    patient_id: str = None
    is_dev: bool = False

    @property
    def is_patient(self):
        return self.role == "Patient"

    @property
    def is_staff(self):
        return self.role in STAFF

    def can(self, area):
        return self.role in ACCESS.get(area, STAFF)


def _user_from_account(account):
    if account.employee:
        display = account.employee.name
    elif account.patient:
        display = account.patient.name
    else:
        display = account.username
    return CurrentUser(
        id=account.id,
        username=account.username,
        role=account.role,
        display_name=display or account.username,
        employee_id=account.employeeID,
        patient_id=account.patientID,
    )


def login_user(account):
    session.clear()
    session["uid"] = account.id
    session.permanent = True


def logout_user():
    session.clear()


def load_current_user():
    """Populate g.user for this request (None when signed out)."""
    from app.models import UserAccount

    g.user = None
    if current_app.config.get("LOGIN_DISABLED"):
        impersonate = current_app.config.get("DEV_LOGIN_AS")
        account = UserAccount.query.filter_by(username=impersonate).first() if impersonate else None
        if account is not None:
            g.user = _user_from_account(account)
            g.user.is_dev = True
        else:
            g.user = CurrentUser(
                id=0, username="dev", role="Manager", display_name="Developer mode", is_dev=True
            )
        return
    uid = session.get("uid")
    if not uid:
        return
    account = db.session.get(UserAccount, uid)
    if account is None or account.isActive is False:
        session.clear()
        return
    g.user = _user_from_account(account)


def enforce_access():
    """before_request hook: sign-in wall + per-blueprint role check."""
    endpoint = request.endpoint or ""
    if endpoint in PUBLIC_ENDPOINTS or endpoint.startswith("static"):
        return None
    if g.user is None:
        if request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json":
            return {"error": "authentication required"}, 401
        return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
    area = request.blueprint
    if area in (None, "auth", "main"):
        return None
    if area == "dashboard" and g.user.is_patient:
        return redirect(url_for("portal.index"))
    if not g.user.can(area):
        abort(403)
    return None


def roles_required(*roles):
    """Restrict a single view to specific roles (on top of blueprint access)."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None or g.user.role not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def home_endpoint(user):
    if user is None:
        return "auth.login"
    return ROLE_HOME.get(user.role, "dashboard.index")
