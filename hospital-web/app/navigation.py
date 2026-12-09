"""Sidebar menu. Items are only shown to roles that can open them."""
from flask import request

STAFF_NAV = [
    ("Overview", [
        {"endpoint": "dashboard.index", "label": "Dashboard", "icon": "grid", "area": "dashboard"},
        {"endpoint": "reports.index", "label": "Reports", "icon": "chart", "area": "reports"},
    ]),
    ("Clinical", [
        {"endpoint": "patients.index", "label": "Patients", "icon": "user", "area": "patients"},
        {"endpoint": "appointments.index", "label": "Appointments", "icon": "calendar", "area": "appointments"},
        {"endpoint": "admissions.index", "label": "Admissions", "icon": "bed", "area": "admissions"},
        {"endpoint": "lab.index", "label": "Lab", "icon": "flask", "area": "lab", "badge": "lab"},
        {"endpoint": "pharmacy.index", "label": "Pharmacy", "icon": "pill", "area": "pharmacy", "badge": "rx"},
        {"endpoint": "followups.index", "label": "Follow-ups", "icon": "activity", "area": "followups"},
        {"endpoint": "surgery.index", "label": "Surgery", "icon": "scalpel", "area": "surgery", "badge": "or"},
    ]),
    ("Hospital", [
        {"endpoint": "staff.index", "label": "Staff", "icon": "users", "area": "staff"},
        {"endpoint": "inventory.index", "label": "Inventory", "icon": "box", "area": "inventory", "badge": "stock"},
        {"endpoint": "financial.index", "label": "Billing", "icon": "receipt", "area": "financial"},
    ]),
    ("Monitoring", [
        {"endpoint": "iot.devices", "label": "Devices", "icon": "cpu", "area": "iot",
         "match": ["iot.devices", "iot.device_detail", "iot.new_device"]},
        {"endpoint": "iot.alerts", "label": "Vital alerts", "icon": "bell", "area": "iot",
         "match": ["iot.alerts"], "badge": "iot"},
        {"endpoint": "iot.thresholds", "label": "Thresholds", "icon": "sliders", "area": "iot",
         "match": ["iot.thresholds"]},
        {"endpoint": "safety.index", "label": "Drug safety", "icon": "shield", "area": "safety", "badge": "safety"},
    ]),
    ("Admin", [
        {"endpoint": "users.index", "label": "User accounts", "icon": "key", "area": "users"},
    ]),
]

PORTAL_NAV = [
    ("My health", [
        {"endpoint": "portal.index", "label": "Overview", "icon": "home", "area": "portal", "match": ["portal.index"]},
        {"endpoint": "portal.appointments", "label": "Appointments", "icon": "calendar", "area": "portal",
         "match": ["portal.appointments", "portal.book"]},
        {"endpoint": "portal.results", "label": "Lab results", "icon": "flask", "area": "portal", "match": ["portal.results"]},
        {"endpoint": "portal.prescriptions", "label": "Prescriptions", "icon": "pill", "area": "portal",
         "match": ["portal.prescriptions"]},
        {"endpoint": "portal.bills", "label": "Bills", "icon": "receipt", "area": "portal", "match": ["portal.bills"]},
    ]),
]


def _is_active(item):
    endpoint = request.endpoint or ""
    if "match" in item:
        return endpoint in item["match"]
    return endpoint.split(".")[0] == item["endpoint"].split(".")[0]


def build_nav(user, badges):
    if user is None:
        return []
    sections = []
    for title, items in (PORTAL_NAV if user.is_patient else STAFF_NAV):
        visible = []
        for item in items:
            if not user.can(item["area"]):
                continue
            entry = dict(item)
            entry["active"] = _is_active(item)
            entry["count"] = badges.get(item["badge"]) if item.get("badge") else None
            visible.append(entry)
        if visible:
            sections.append({"title": title, "items": visible})
    return sections


def page_title_for(sections):
    for section in sections:
        for item in section["items"]:
            if item["active"]:
                return section["title"], item["label"]
    return None, None
