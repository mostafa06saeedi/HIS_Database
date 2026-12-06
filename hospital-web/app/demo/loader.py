"""
Offline demo database.

Builds a SQLite copy of the team's own sample data by reading sample.sql
and phase2_sample.sql directly (no hand-written fixtures to drift out of
sync), then replays what the T-SQL triggers would have produced on SQL
Server: lab & IoT alerts, inventory levels, invoice totals, OR status,
prescription safety alerts and the daily department snapshot.

The sample data's last recorded activity is the day before DEMO_ANCHOR.
Every date is shifted by
(today - DEMO_ANCHOR) so the dashboards always look "live" — except birth
dates, which stay put so patient ages remain correct.
"""
import logging
import re
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path

from sqlalchemy import Boolean, Date, DateTime, Float, Integer, LargeBinary, Time, inspect

from app.extensions import db

log = logging.getLogger(__name__)

DEMO_ANCHOR = date(2026, 7, 8)
SAMPLE_FILES = ("sample.sql", "phase2_sample.sql")
UNSHIFTED_COLUMNS = {("patient", "datebirth")}
# Columns that legitimately point into the future (bookings, schedules).
# Every other date is an *event* and is clamped to "now" after shifting —
# phase2_sample.sql was written ~10 days after sample.sql, so a few of its
# events would otherwise land after today.
FUTURE_OK_COLUMNS = {
    ("appointment", "date"),
    ("surgeryrecord", "scheduledStart"),
    ("followup", "nextFollowUpDate"),
    ("shift", "shiftDate"),
}

INSERT_RE = re.compile(
    r"^INSERT\s+INTO\s+\[?(\w+)\]?\s*\(([^)]*)\)\s*VALUES\s*(.*)$", re.S | re.I
)
BED_UPDATE_RE = re.compile(
    r"^UPDATE\s+\[bed\]\s+SET\s+\[status\]\s*=\s*N?'(\w+)'\s+WHERE\s+\[id\]\s*=\s*(\d+)$", re.I
)
EXEC_RE = re.compile(r"^EXEC\s+\[?(\w+)\]?\s*(.*)$", re.S | re.I)
PARAM_RE = re.compile(r"@(\w+)\s*=\s*(N?'(?:[^']|'')*'|-?\d+(?:\.\d+)?|NULL)", re.I)
PASSWORD_RE = re.compile(r"\+\s*N?'((?:[^']|'')*)'\s*\)\s*$")


class Expression(str):
    """A non-literal SQL value (function call, variable...)."""


# ---------------------------------------------------------------------------
# T-SQL parsing
# ---------------------------------------------------------------------------

def split_statements(sql):
    """Split a T-SQL script on ';' and GO, ignoring comments and strings."""
    statements, buffer = [], []
    i, n = 0, len(sql)
    in_string = False

    def flush():
        statement = "".join(buffer).strip()
        buffer.clear()
        if statement:
            statements.append(statement)

    while i < n:
        ch = sql[i]
        if in_string:
            buffer.append(ch)
            if ch == "'":
                if i + 1 < n and sql[i + 1] == "'":
                    buffer.append("'")
                    i += 2
                    continue
                in_string = False
            i += 1
            continue
        if ch == "'":
            in_string = True
            buffer.append(ch)
            i += 1
            continue
        if sql.startswith("--", i):
            end = sql.find("\n", i)
            i = n if end == -1 else end
            continue
        if sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        if ch == ";":
            flush()
            i += 1
            continue
        at_line_start = i == 0 or sql[i - 1] == "\n"
        if at_line_start and sql[i:i + 2].upper() == "GO":
            end = sql.find("\n", i)
            rest = sql[i + 2: n if end == -1 else end]
            if rest.strip() == "":
                flush()
                i = n if end == -1 else end
                continue
        buffer.append(ch)
        i += 1
    flush()
    return statements


def _read_string(text, i):
    """text[i] is the opening quote. Returns (value, index after closing quote)."""
    out = []
    j = i + 1
    while j < len(text):
        if text[j] == "'":
            if j + 1 < len(text) and text[j + 1] == "'":
                out.append("'")
                j += 2
                continue
            return "".join(out), j + 1
        out.append(text[j])
        j += 1
    raise ValueError("unterminated string literal")


def _read_value(text, i):
    if text[i] in "Nn" and i + 1 < len(text) and text[i + 1] == "'":
        i += 1
    if text[i] == "'":
        return _read_string(text, i)
    depth = 0
    j = i
    while j < len(text):
        ch = text[j]
        if ch == "'":
            _, j = _read_string(text, j)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        elif ch == "," and depth == 0:
            break
        j += 1
    token = text[i:j].strip()
    if token.upper() == "NULL":
        return None, j
    try:
        return int(token), j
    except ValueError:
        pass
    try:
        return float(token), j
    except ValueError:
        return Expression(token), j


def parse_rows(values_text):
    rows = []
    i, n = 0, len(values_text)
    while i < n:
        if values_text[i] != "(":
            i += 1
            continue
        i += 1
        row = []
        while i < n:
            while i < n and values_text[i].isspace():
                i += 1
            if values_text[i] == ")":
                i += 1
                break
            value, i = _read_value(values_text, i)
            row.append(value)
            while i < n and values_text[i].isspace():
                i += 1
            if i < n and values_text[i] == ",":
                i += 1
            elif i < n and values_text[i] == ")":
                i += 1
                break
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Value conversion
# ---------------------------------------------------------------------------

class Shifter:
    def __init__(self, days, today=None):
        self.delta = timedelta(days=days)
        self.today = today or date.today()
        self.now = datetime.now().replace(microsecond=0)

    def date(self, value, clamp=False):
        shifted = value + self.delta
        return min(shifted, self.today) if clamp else shifted

    def datetime(self, value, clamp=False):
        shifted = value + self.delta
        return min(shifted, self.now) if clamp else shifted


def _parse_datetime(text):
    text = text.strip()
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, pattern)
        except ValueError:
            continue
    raise ValueError(f"unrecognised datetime literal {text!r}")


def _convert(value, column, table_name, shifter):
    if value is None:
        return None
    if isinstance(value, Expression):
        if value.upper().startswith("GETDATE"):
            value = DEMO_ANCHOR.isoformat() + " 12:00:00"
        else:
            return None
    col_type = column.type
    key = (table_name, column.name)
    shift = key not in UNSHIFTED_COLUMNS
    clamp = key not in FUTURE_OK_COLUMNS
    if isinstance(col_type, DateTime):
        parsed = _parse_datetime(str(value))
        return shifter.datetime(parsed, clamp) if shift else parsed
    if isinstance(col_type, Date):
        parsed = _parse_datetime(str(value)).date()
        return shifter.date(parsed, clamp) if shift else parsed
    if isinstance(col_type, Time):
        return datetime.strptime(str(value)[:8], "%H:%M:%S").time()
    if isinstance(col_type, Boolean):
        return bool(int(value))
    if isinstance(col_type, Integer):
        return int(value)
    if isinstance(col_type, Float):
        return float(value)
    if isinstance(col_type, LargeBinary):
        return None
    return str(value)


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

class DemoLoader:
    def __init__(self, sql_dir, today=None):
        self.sql_dir = Path(sql_dir)
        self.today = today or date.today()
        self.shifter = Shifter((self.today - DEMO_ANCHOR).days, self.today)
        self.tables = db.metadata.tables
        self.counts = {}
        self.skipped = {}
        self.timing_backfill_ids = []
        self.stat_dates = []
        self.phase2_item_ids = []
        self.current_file = None

    # -- statements -------------------------------------------------------
    def run(self):
        for name in SAMPLE_FILES:
            path = self.sql_dir / name
            if not path.exists():
                log.warning("demo: %s not found, skipping", path)
                continue
            self.current_file = name
            for statement in split_statements(path.read_text(encoding="utf-8")):
                self.execute(statement)
        self.apply_derived()
        db.session.commit()
        return self.counts

    def execute(self, statement):
        head = statement.split(None, 2)
        keyword = head[0].upper() if head else ""
        if keyword == "INSERT":
            self.insert(statement)
        elif keyword == "UPDATE":
            self.update(statement)
        elif keyword == "EXEC":
            self.exec_procedure(statement)
        else:
            self.skipped[keyword] = self.skipped.get(keyword, 0) + 1

    def insert(self, statement):
        match = INSERT_RE.match(statement)
        if not match:
            self.skipped["INSERT?"] = self.skipped.get("INSERT?", 0) + 1
            return
        table_name, columns_text, values_text = match.groups()
        table = self.tables.get(table_name)
        if table is None:
            self.skipped[f"table {table_name}"] = self.skipped.get(f"table {table_name}", 0) + 1
            return
        columns = [c.strip().strip("[]") for c in columns_text.split(",")]
        records = []
        for row in parse_rows(values_text):
            if table_name == "UserAccount":
                records.append(self.user_account(columns, row))
                continue
            record = {}
            for column_name, value in zip(columns, row):
                column = table.c.get(column_name)
                if column is None:
                    continue
                record[column.name] = _convert(value, column, table_name, self.shifter)
            if table_name == "invoice":
                record.setdefault("paidAmount", 0.0)
            records.append(record)
        if not records:
            return
        db.session.execute(table.insert(), records)
        self.counts[table_name] = self.counts.get(table_name, 0) + len(records)
        if table_name == "prescriptionitem" and self.current_file == "phase2_sample.sql":
            self.phase2_item_ids.extend(r["id"] for r in records if r.get("id"))

    def user_account(self, columns, row):
        values = dict(zip(columns, row))
        from app.services.ops import hash_password

        expression = str(values.get("passwordHash") or "")
        match = PASSWORD_RE.search(expression)
        password = match.group(1).replace("''", "'") if match else "Passw0rd!"
        salt = str(uuid.uuid4()).upper()
        return {
            "username": values.get("username"),
            "passwordHash": hash_password(password, salt),
            "passwordSalt": salt,
            "role": values.get("role"),
            "patientID": values.get("patientID"),
            "employeeID": values.get("employeeID"),
            "isActive": True,
            "createdAt": self.shifter.datetime(datetime.combine(DEMO_ANCHOR, time(8, 0)), clamp=True),
        }

    def update(self, statement):
        bed = BED_UPDATE_RE.match(" ".join(statement.split()))
        if bed:
            status, bed_id = bed.groups()
            db.session.execute(
                self.tables["bed"].update().where(self.tables["bed"].c.id == int(bed_id)).values(status=status)
            )
            return
        compact = " ".join(statement.split())
        if compact.upper().startswith("UPDATE [APPOINTMENT]") and "checkInTime" in compact:
            ids = re.search(r"WHERE\s+\[id\]\s+IN\s*\(([^)]*)\)", compact, re.I)
            if ids:
                self.timing_backfill_ids = [int(x) for x in ids.group(1).split(",") if x.strip()]
            return
        self.skipped["UPDATE?"] = self.skipped.get("UPDATE?", 0) + 1

    def exec_procedure(self, statement):
        match = EXEC_RE.match(statement)
        if not match:
            return
        name, args = match.groups()
        params = {}
        for key, raw in PARAM_RE.findall(args):
            if raw.upper() == "NULL":
                params[key] = None
            elif raw.lstrip("N").startswith("'"):
                params[key] = raw.lstrip("N")[1:-1].replace("''", "'")
            else:
                params[key] = float(raw) if "." in raw else int(raw)
        if name == "sp_ScheduleSurgery":
            from app.models import SurgeryRecord

            db.session.add(SurgeryRecord(
                operatingRoomID=params.get("operatingRoomID"),
                patientID=params.get("patientID"),
                admissionID=params.get("admissionID"),
                surgeonID=params.get("surgeonID"),
                procedureName=params.get("procedureName"),
                scheduledStart=self.shifter.datetime(_parse_datetime(params["scheduledStart"])),
                status="Scheduled",
            ))
            db.session.flush()
        elif name == "sp_RefreshDailyDepartmentStats" and params.get("statDate"):
            self.stat_dates.append(self.shifter.date(_parse_datetime(params["statDate"]).date(), clamp=True))
        else:
            self.skipped[f"EXEC {name}"] = self.skipped.get(f"EXEC {name}", 0) + 1

    # -- trigger replay ---------------------------------------------------
    def apply_derived(self):
        from app.models import (
            Appointment, Invoice, LabImagingRequest, LabResult, Log,
            PrescriptionItem, Storage, StorageTransaction, SurgeryRecord,
        )
        from app.services import ops

        db.session.flush()

        # phase2_sample.sql: appointment timing backfill
        for appointment in Appointment.query.filter(Appointment.id.in_(self.timing_backfill_ids or [-1])):
            if not appointment.date or not appointment.time:
                continue
            base = datetime.combine(appointment.date, appointment.time)
            key = appointment.id
            appointment.checkInTime = base - timedelta(minutes=4 + key % 11)
            appointment.serviceStartTime = base + timedelta(minutes=3 + key % 26)
            appointment.checkOutTime = base + timedelta(minutes=25 + key % 26 + 8 + key % 14)

        # trg_storagetransaction_update_inventory
        for storage in Storage.query.all():
            level = storage.inventory or 0
            for tx in StorageTransaction.query.filter_by(storageID=storage.id):
                level += (tx.quantity or 0) if tx.type == "IN" else -(tx.quantity or 0)
            storage.inventory = level

        # trg_invoiceitem_recalculate_total + trg_payment_update_invoice
        for invoice in Invoice.query.all():
            ops._recalculate_invoice(invoice)
            paid = sum(p.amount or 0 for p in invoice.payments)
            invoice.paidAmount = (invoice.paidAmount or 0) + paid
            total = invoice.total_amount or 0
            if total > 0 and invoice.paidAmount >= total:
                invoice.status = "Paid"
            elif invoice.paidAmount > 0:
                invoice.status = "PartiallyPaid"
            else:
                invoice.status = "Unpaid"

        # trg_labresult_critical_alert
        for result in LabResult.query.order_by(LabResult.id):
            request = db.session.get(LabImagingRequest, result.LabimagingrequestID)
            if request is None:
                continue
            alert = ops._mirror_lab_alert(result, request)
            if alert is not None and result.date:
                alert.createdAt = result.date

        # trg_iotlog_alert
        for reading in Log.query.order_by(Log.id):
            ops._mirror_iot_alert(reading)

        # trg_surgeryrecord_or_status (rows replayed in id order)
        for surgery in SurgeryRecord.query.order_by(SurgeryRecord.id):
            room = surgery.operating_room
            if room is None:
                continue
            if surgery.actualStart and not surgery.actualEnd:
                room.status = "Occupied"
            if surgery.actualEnd or surgery.status == "Cancelled":
                room.status = "Free"

        # trg_prescriptionitem_safety_check (only exists once Phase 2 is installed)
        for item_id in self.phase2_item_ids:
            item = db.session.get(PrescriptionItem, item_id)
            if item is not None:
                ops._mirror_safety_alerts(item, item.prescription)

        db.session.flush()

        # sp_RefreshDailyDepartmentStats, for the sample's dates plus today
        for stat_date in sorted(set(self.stat_dates + [self.today])):
            ops.refresh_daily_department_stats(stat_date, commit=False)


def build_demo_database(sql_dir, today=None):
    """Drop + recreate every table and load the sample data. SQLite only."""
    if db.engine.dialect.name != "sqlite":
        raise RuntimeError("The demo loader only runs against the SQLite demo database.")
    db.drop_all()
    db.create_all()
    loader = DemoLoader(sql_dir, today=today)
    counts = loader.run()
    if not counts:
        _seed_minimal()
        counts = {"minimal": 1}
    log.info("demo database ready: %s (skipped: %s)", counts, loader.skipped)
    return counts


def _seed_minimal():
    """Fallback when the sample SQL files aren't next to the app: one
    department, one manager and a login so the console is still usable."""
    from app.models import AdminStaff, Department, Employee
    from app.services import ops

    dept = Department(name="Administration", type="Administrative")
    db.session.add(dept)
    db.session.flush()
    manager = Employee(departmentID=dept.id, name="Demo Manager", contractType="Full-Time", role="Manager")
    db.session.add(manager)
    db.session.flush()
    db.session.add(AdminStaff(employeeID=manager.id, role="Manager"))
    db.session.commit()
    ops.create_account("manager", "Passw0rd!", "Manager", employee_id=manager.id)


def ensure_demo_database(app):
    """Create + seed the SQLite demo database on first start."""
    if db.engine.dialect.name != "sqlite" or not app.config.get("DEMO_AUTOSEED", True):
        return False
    inspector = inspect(db.engine)
    if inspector.has_table("patient") and inspector.has_table("UserAccount"):
        from app.models import UserAccount

        if db.session.query(UserAccount.id).first() is not None:
            return False
    build_demo_database(app.config.get("DEMO_SQL_DIR"))
    return True
