# 🏥 HIS Ops Console — Flask web app

A staff-facing **hospital command center** plus a **patient self-service portal**, built directly on the team's SQL Server schema (Phase 1 + Phase 2, 44 tables). Every model maps 1:1 to a table in `schemas.sql` / `phase2_schemas.sql`; every write path mirrors a stored procedure, and the T-SQL triggers stay in charge of the business rules.

![Command Center](../docs/screenshots/dashboard.jpg)

---

## ✨ What's inside

| Area | What you can do |
|---|---|
| **Command Center** | Live KPIs with sparklines, patient-flow chart, alert center, animated bedside **ECG monitors** fed by IoT readings, full bed board, OR status, today's visits, activity stream, occupancy / appointment / revenue charts — counters auto-refresh every 30 s |
| **Patients** | Search + filters (admitted, gender, insurance), registration, a tabbed patient record: care timeline, vitals, ICD diagnoses + treatment outcomes, allergies, medical record (BMI), encounters, drug history, labs, follow-ups, billing |
| **Appointments** | Book (conflict-checked), reschedule, cancel, **check-in → start visit → complete** flow with wait/visit timing, today / upcoming / past views |
| **Admissions & Beds** | Admit (free beds only), transfer, discharge with confirmation, interactive **bed board** with tooltips, length of stay, 30-day readmission flag |
| **Lab & Imaging** | Order against an appointment or admission, record results against `isCritical` reference ranges (visual range gauge), critical results raise alerts automatically, confirm/resolve queue |
| **Pharmacy** | Issue e-prescriptions, add drugs with **interaction & allergy checks** (severe pairs rejected), dispense from storage (stock decreases), drug catalogue + interaction pairs |
| **Inventory** | Stock levels per storage location, IN/OUT movements (never below zero), new storage locations |
| **Billing** | Invoices with insurance/patient split, line items, payments ledger, progress bars, printable invoice |
| **Staff & Shifts** | ISA-aware directory (doctor/surgeon/nurse/admin), staff profiles, weekly **shift roster** with assignment |
| **IoT & Smart Alerts** | Device registry, per-measurement charts with the normal band, assign/unassign, log readings (threshold check), vital-alert queue, global + patient-specific thresholds |
| **Phase 2** | Follow-up queue (upcoming/overdue), **OR board** with live timers & utilisation, prescription safety triage, **Reports & KPIs** (disease frequency, treatment effectiveness, readmission rate, length of stay, wait time, workload, drug consumption, alert frequency, occupancy history) with CSV export |
| **Patient portal** | Patients sign in and see only their own appointments (book/cancel), lab results, prescriptions and bills — the web version of the `vw_My*` views |
| **Accounts** | Sign-in compatible with `sp_Login` hashes, role-based access, password change, account administration (create / reset / disable) |

**UI details:** dark + light theme, collapsible sidebar, mobile layout, global search / command palette (<kbd>Ctrl</kbd>+<kbd>K</kbd> or <kbd>/</kbd>), notification center, toasts, confirmation dialogs, sortable + filterable tables with CSV export, count-up KPIs, empty states and a print stylesheet. No front-end build step — one CSS file, one JS file, Chart.js vendored for offline use.

| | |
|---|---|
| ![Patient record](../docs/screenshots/patient-record.jpg) | ![Bed board](../docs/screenshots/bed-board.jpg) |
| ![Operating rooms](../docs/screenshots/operating-rooms.jpg) | ![Reports](../docs/screenshots/reports.jpg) |
| ![IoT device](../docs/screenshots/iot-device.jpg) | ![Patient portal](../docs/screenshots/patient-portal.jpg) |
| ![Light theme](../docs/screenshots/dashboard-light.jpg) | ![Sign in](../docs/screenshots/login.jpg) |

---

## 🚀 Quick start (offline demo — no SQL Server needed)

```bash
cd hospital-web
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

Open <http://localhost:5000>. On first start the app builds `demo.db` (SQLite) **from the repository's own `sample.sql` + `phase2_sample.sql`** and replays what the triggers would have produced (bed status, lab/IoT alerts, inventory, invoice totals, OR status, safety alerts, daily stats). Dates are shifted so the sample's "today" is your today.

Every seeded account uses the password **`Passw0rd!`** — the login page has one-click buttons:

| Role | Username | Sees |
|---|---|---|
| Manager | `betty.miller` | everything incl. reports, billing, user accounts |
| Doctor | `cynthia.carter` | patients, appointments, admissions, labs, pharmacy, OR, follow-ups, reports |
| Nurse | `daniel.campbell` | patients, appointments, admissions, labs, IoT alerts, OR |
| Pharmacist | `jeffrey.thomas` | pharmacy, inventory, safety alerts |
| LabTech | `linda.lewis` | lab & imaging |
| Reception | `ashley.rivera` | patients, appointments, admissions, billing |
| Patient | `laura.young` | the patient portal only |

Rebuild the demo data any time with `flask --app run.py demo-reset`.

## 🔌 Connect to the real SQL Server

1. Create the database by running the scripts from the repository root **in this order**:
   `schemas.sql` → `functions.sql` → `triggers.sql` → `views.sql` → `procedures.sql` → `security_login_system.sql` → `sample.sql` → `phase2_schemas.sql` → `phase2_functions.sql` → `phase2_triggers.sql` → `phase2_views.sql` → `phase2_procedures.sql` → `phase2_sample.sql`
2. Install the [ODBC Driver 17/18 for SQL Server](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server).
3. `copy .env.example .env` and set `DATABASE_URL` + `SECRET_KEY` (examples inside).
4. `python run.py` — sign in with any account from `sample.sql` (password `Passw0rd!`).

### How the app stays faithful to the database

* **Triggers stay in charge.** On SQL Server the app only writes base rows; `trg_admission_bed_occupy`, `trg_labresult_critical_alert`, `trg_iotlog_alert`, `trg_invoiceitem_recalculate_total`, `trg_payment_update_invoice`, `trg_storagetransaction_update_inventory`, `trg_prescriptionitem_safety_check`, `trg_surgeryrecord_or_status`… do the rest. Their effects are reproduced in Python **only** on the SQLite demo (`app/services/backend.py`), so nothing is applied twice.
* **Trigger-safe inserts.** SQL Server rejects `OUTPUT inserted.id` on tables with triggers, so those models are mapped with `implicit_returning=False`; `appointment` (an `INSTEAD OF` trigger) is inserted and read back exactly like `sp_BookAppointment`.
* **Readable errors.** A `RAISERROR` from a trigger (e.g. *"Selected bed is not currently free."*) is shown to the user as a message instead of a 500 page.
* **Same password hashes.** `HASHBYTES('SHA2_256', CONVERT(nvarchar(36), salt) + password)` is reproduced byte-for-byte, so accounts created by `sp_Register*Login` sign in here and accounts created here work with `sp_Login`.
* **Same rules as the procedures:** conflict-checked bookings, severe drug interactions rejected (`sp_AddPrescriptionItem`), staff roles validated against the ISA subtype (`sp_RegisterEmployeeLogin`), no negative stock, `CK_*` constraint values used verbatim in every form.

## 🔐 Roles & security

* Session sign-in (12 h), CSRF protection on every form, role checks per module (see table above), patients scoped to their own national ID.
* `LOGIN_DISABLED=1` (optionally with `DEV_LOGIN_AS=<username>`) skips the login for local development and screenshots — never enable it on a shared server.

## 🧪 Tests

```bash
python smoketest.py
```

Builds a throwaway demo database, signs in as every role, renders every page and drives **every write action through the real forms**, then checks the database actually changed — bed status after admit/transfer/discharge, critical lab result → alert, allergy → safety alert, severe interaction rejected, inventory after dispensing, invoice totals and status, IoT threshold priority (patient override beats global), OR status, role-based 403s and portal isolation. It ends with `All checks passed.` (239 checks).

## 🗂️ Project structure

```
hospital-web/
├── app/
│   ├── __init__.py        # app factory, hooks, error pages, CLI (demo-reset, create-account)
│   ├── config.py          # env-driven settings (live SQL Server vs demo SQLite)
│   ├── auth.py            # sign-in, roles, per-module access
│   ├── navigation.py      # sidebar definition + live badges
│   ├── ui.py              # Jinja filters (status tones, dates, money, avatars…)
│   ├── models/            # one file per module — mirrors the SQL schema exactly
│   ├── services/
│   │   ├── ops.py         # every write operation (mirrors the stored procedures)
│   │   ├── analytics.py   # dashboard / notification / KPI queries
│   │   └── backend.py     # SQL Server vs SQLite awareness
│   ├── demo/loader.py     # builds the demo DB from sample.sql + phase2_sample.sql
│   ├── blueprints/        # one package per module (routes + forms)
│   ├── templates/         # shared/base.html + shared/macros.html + one folder per module
│   └── static/            # css/app.css (design system), js/app.js, vendor/chart.umd.min.js
├── run.py
├── smoketest.py
└── requirements.txt
```

## ⚙️ Configuration

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | *(unset → `demo.db`)* | SQLAlchemy URL of the SQL Server database |
| `SECRET_KEY` | `dev-key-change-me` | session signing key — always set it |
| `DEMO_AUTOSEED` | `1` | build the SQLite demo on first start |
| `LOGIN_DISABLED` / `DEV_LOGIN_AS` | off | development shortcuts (see above) |
| `HOSPITAL_NAME` | `HIS Ops Console` | name shown in the UI |
| `PORT`, `HOST`, `FLASK_DEBUG` | `5000`, `0.0.0.0`, `1` | `run.py` server options |
