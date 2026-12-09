# HIS web console (Flask)

A web app for hospital staff plus a small portal for patients, built on the team's SQL Server schema (Phase 1 + Phase 2, 44 tables). Every model maps 1:1 to a table in `schemas.sql` / `phase2_schemas.sql`, every write follows the matching stored procedure, and the T-SQL triggers stay in charge of the business rules.

![Dashboard](../docs/screenshots/dashboard.jpg)

## Pages

| Area | What you can do |
|---|---|
| Dashboard | Free beds, inpatients, today's appointments, open alerts, admissions/discharges chart, beds per department, latest vital signs, upcoming surgeries |
| Patients | Search and filters (admitted, gender, insurance), registration, patient page with history, vitals, ICD diagnoses and treatment outcomes, allergies, medical record (BMI), visits, prescriptions, labs, follow-ups, bills |
| Appointments | Book (conflict-checked), reschedule, cancel, check-in → start visit → complete with wait and visit times |
| Admissions | Admit (free beds only), transfer, discharge, bed board, length of stay, 30-day readmission flag |
| Lab | Requests for an appointment or admission, results against the `isCritical` reference ranges, automatic alerts for out-of-range results |
| Pharmacy | Prescriptions, drugs checked for interactions and allergies (severe pairs are rejected), dispensing from storage, drug list and interaction pairs |
| Inventory | Stock per storage location, in/out movements (never below zero), new locations |
| Billing | Invoices with the insurance/patient split, items, payments, printable invoice |
| Staff | Staff list by subtype (doctor/surgeon/nurse/admin), staff pages, weekly shifts |
| Devices | Device list, readings per measurement with the alert limits, assign/unassign, add readings, vital alerts, global and per-patient thresholds |
| Phase 2 | Follow-ups (upcoming/overdue), operating rooms and utilisation, drug safety warnings, reports (diagnoses, treatment outcomes, readmission rate, length of stay, wait time, workload, dispensed drugs, alerts, occupancy) with CSV export |
| Patient portal | Patients see only their own appointments (book/cancel), lab results, prescriptions and bills, the web version of the `vw_My*` views |
| Accounts | Sign-in compatible with `sp_Login` hashes, role-based access, password change, account management (create / reset / disable) |

Also: light and dark theme, mobile layout, sortable tables with CSV export, a print stylesheet. There is no front-end build step.

| | |
|---|---|
| ![Patient page](../docs/screenshots/patient-record.jpg) | ![Bed board](../docs/screenshots/bed-board.jpg) |
| ![Operating rooms](../docs/screenshots/operating-rooms.jpg) | ![Reports](../docs/screenshots/reports.jpg) |
| ![Device readings](../docs/screenshots/iot-device.jpg) | ![Patient portal](../docs/screenshots/patient-portal.jpg) |
| ![Dark theme](../docs/screenshots/dashboard-dark.jpg) | ![Sign in](../docs/screenshots/login.jpg) |

## Quick start (demo data, no SQL Server needed)

```bash
cd hospital-web
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

Open <http://localhost:5000>. On first start the app builds `demo.db` (SQLite) from the repository's own `sample.sql` + `phase2_sample.sql` and replays what the triggers would have done (bed status, lab/IoT alerts, inventory, invoice totals, OR status, safety alerts, daily stats). Dates are shifted so the sample's "today" is your today.

All sample accounts use the password `Passw0rd!` (the login page lists them, click one to sign in):

| Role | Username | Can open |
|---|---|---|
| Manager | `betty.miller` | everything, including reports, billing and user accounts |
| Doctor | `cynthia.carter` | patients, appointments, admissions, lab, pharmacy, surgery, follow-ups, reports |
| Nurse | `daniel.campbell` | patients, appointments, admissions, lab, vital alerts, surgery |
| Pharmacist | `jeffrey.thomas` | pharmacy, inventory, drug safety |
| LabTech | `linda.lewis` | lab |
| Reception | `ashley.rivera` | patients, appointments, admissions, billing |
| Patient | `laura.young` | the patient portal only |

Rebuild the demo data with `flask --app run.py demo-reset`.

## Using the real SQL Server

1. Create the database by running the scripts in the repository root in this order:
   `schemas.sql` → `functions.sql` → `triggers.sql` → `views.sql` → `procedures.sql` → `security_login_system.sql` → `sample.sql` → `phase2_schemas.sql` → `phase2_functions.sql` → `phase2_triggers.sql` → `phase2_views.sql` → `phase2_procedures.sql` → `phase2_sample.sql`
2. Install the [ODBC Driver 17/18 for SQL Server](https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server).
3. `copy .env.example .env` and set `DATABASE_URL` and `SECRET_KEY` (examples are in the file).
4. `python run.py` and sign in with any account from `sample.sql` (password `Passw0rd!`).

### How it stays consistent with the database

* **The triggers do the work.** On SQL Server the app only writes the base rows; `trg_admission_bed_occupy`, `trg_labresult_critical_alert`, `trg_iotlog_alert`, `trg_invoiceitem_recalculate_total`, `trg_payment_update_invoice`, `trg_storagetransaction_update_inventory`, `trg_prescriptionitem_safety_check`, `trg_surgeryrecord_or_status` and the others handle the rest. Their effects are reproduced in Python only for the SQLite demo (`app/services/backend.py`), so nothing runs twice.
* **Inserts into tables with triggers.** SQL Server rejects `OUTPUT inserted.id` on tables with triggers, so those models use `implicit_returning=False`. `appointment` has an `INSTEAD OF` trigger and is inserted and read back the same way `sp_BookAppointment` does it.
* **Errors from the database** (for example *"Selected bed is not currently free."* from a trigger) are shown as a message on the page instead of a 500 error.
* **Same password hashes.** `HASHBYTES('SHA2_256', CONVERT(nvarchar(36), salt) + password)` is reproduced byte for byte, so accounts made by `sp_Register*Login` can sign in here and accounts made here work with `sp_Login`.
* **Same rules as the procedures:** no double bookings, severe drug interactions rejected (`sp_AddPrescriptionItem`), staff roles checked against the employee's subtype (`sp_RegisterEmployeeLogin`), no negative stock, and the `CK_*` constraint values used as-is in the forms.

## Speed

The pages are kept light on purpose:

* No web fonts, CSS framework or front-end build. One stylesheet (~19 KB) and one script (~9 KB), both cached by the browser for a week.
* Chart.js is only downloaded on pages that actually show a chart, and after the page has rendered.
* List pages load related rows (patient, doctor, bed, ...) together with the main query instead of one extra query per row, and the reports use `GROUP BY` queries instead of loading whole tables into Python.
* The sidebar counters come from a single query.

Measured on the demo database with the Flask test client (18 pages, before → after this version):

| | Before | After |
|---|---|---|
| SQL queries (all 18 pages) | 1731 | 164 |
| Server time (sum of median per page) | 462 ms | 105 ms |
| HTML (all 18 pages) | 975 KB | 556 KB |
| CSS + JS on every page | 88 KB + 206 KB Chart.js + Google Fonts | 28 KB |

Against a remote SQL Server the difference in query count matters even more, since every query is a network round trip.

## Roles and security

* Session sign-in (12 h), CSRF protection on every form, role checks per module (see the table above), and patients only ever see rows for their own national ID.
* `LOGIN_DISABLED=1` (optionally with `DEV_LOGIN_AS=<username>`) skips the login for local development and screenshots. Never turn it on for a shared server.

## Tests

```bash
python smoketest.py
```

It builds a throwaway demo database, signs in as every role, opens every page and goes through every write action using the real forms, then checks that the database actually changed: bed status after admit/transfer/discharge, critical lab result → alert, allergy → safety alert, severe interaction rejected, stock after dispensing, invoice totals and status, IoT threshold priority (patient-specific beats global), OR status, 403s per role and portal isolation. It ends with `All checks passed.` (237 checks).

## Project structure

```
hospital-web/
├── app/
│   ├── __init__.py        # app factory, hooks, error pages, CLI (demo-reset, create-account)
│   ├── config.py          # settings from environment variables (SQL Server or demo SQLite)
│   ├── auth.py            # sign-in, roles, access per module
│   ├── navigation.py      # sidebar items and counters
│   ├── ui.py              # Jinja filters (status colours, dates, money)
│   ├── models/            # one file per module, mirrors the SQL schema
│   ├── services/
│   │   ├── ops.py         # all write operations (follow the stored procedures)
│   │   ├── analytics.py   # dashboard, bed board and sidebar queries
│   │   └── backend.py     # SQL Server vs SQLite differences
│   ├── demo/loader.py     # builds the demo DB from sample.sql + phase2_sample.sql
│   ├── blueprints/        # one package per module (routes + forms)
│   ├── templates/         # shared/base.html, shared/macros.html, one folder per module
│   └── static/            # css/app.css, js/app.js, icons.svg, vendor/chart.umd.min.js
├── run.py
├── smoketest.py
└── requirements.txt
```

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | *(unset → `demo.db`)* | SQLAlchemy URL of the SQL Server database |
| `SECRET_KEY` | `dev-key-change-me` | session signing key, always set it |
| `DEMO_AUTOSEED` | `1` | build the SQLite demo on first start |
| `LOGIN_DISABLED` / `DEV_LOGIN_AS` | off | development shortcuts (see above) |
| `HOSPITAL_NAME` | `HIS Ops Console` | name shown in the UI |
| `PORT`, `HOST`, `FLASK_DEBUG` | `5000`, `0.0.0.0`, `0` | `run.py` server options (`FLASK_DEBUG=1` reloads templates while you edit) |
