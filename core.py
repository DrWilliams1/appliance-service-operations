"""Transactional appliance-service workflows backed by SQLite.

The product catalogue is sourced separately. Customers, appointments, generic
parts, prices and mock payments are explicitly demonstration data. Dates used
for appointments are local America/New_York wall times; business hours avoid
the DST transition hour. Audit timestamps use UTC.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


APP_ID = 1095978831
SCHEMA_VERSION = 1
DEMO_PASSWORD = "DemoService2026!"
CATEGORIES = ("refrigerator", "dishwasher", "washer")
ROLES = {
    "create_customer": {"manager", "dispatcher"},
    "create_asset": {"manager", "dispatcher"},
    "open_job": {"manager", "dispatcher"},
    "schedule": {"manager", "dispatcher"},
    "estimate": {"manager", "technician"},
    "approve": {"manager", "dispatcher"},
    "reserve_parts": {"manager", "inventory"},
    "complete": {"manager", "technician"},
    "invoice": {"manager", "dispatcher"},
    "pay_invoice": {"manager", "dispatcher"},
    "cancel": {"manager", "dispatcher"},
    "receive_stock": {"manager", "inventory"},
}


class DomainError(ValueError):
    """A rejected business operation, safe to show to the user."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _integer(value, label, minimum=1, maximum=1_000_000_000):
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainError(f"{label} must be an integer.")
    if not minimum <= value <= maximum:
        raise DomainError(f"{label} must be between {minimum} and {maximum}.")
    return value


def _text(value, label, maximum=2000):
    if not isinstance(value, str) or not value.strip():
        raise DomainError(f"{label} is required.")
    value = value.strip()
    if len(value) > maximum or "\x00" in value:
        raise DomainError(f"{label} must be at most {maximum} characters without null bytes.")
    return value


def _password_hash(password):
    salt = secrets.token_hex(16)
    rounds = 260_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), rounds).hex()
    return f"pbkdf2_sha256${rounds}${salt}${digest}"


def _password_matches(password, encoded):
    try:
        algorithm, rounds, salt, expected = encoded.split("$")
        if algorithm != "pbkdf2_sha256" or not 100_000 <= int(rounds) <= 1_000_000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(rounds)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, AttributeError):
        return False


def _public_user(row):
    return {key: row[key] for key in ("id", "username", "display_name", "role")}


def _connect(db_path):
    connection = sqlite3.connect(str(db_path), timeout=15, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=15000")
    return connection


def initialize(db_path, models_csv):
    """Create a fresh demonstration database, or validate a compatible one.

    An existing database is never reset or reseeded. A changed catalogue needs
    a separate database so saved asset references remain reproducible.
    """
    db_path, models_csv = Path(db_path), Path(models_csv)
    if not models_csv.is_file():
        raise DomainError("The real-data catalogue is missing. Restore data/models.csv first.")
    catalogue_hash = hashlib.sha256(models_csv.read_bytes()).hexdigest()
    with models_csv.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = ("model_id", "category", "brand", "model_number", "annual_kwh",
                   "source_dataset", "source_id", "source_url")
        if not set(columns).issubset(reader.fieldnames or []):
            raise DomainError("The catalogue is missing required fields.")
        rows = list(reader)
    seen = set()
    for row in rows:
        if row["model_id"] in seen or row["category"] not in CATEGORIES:
            raise DomainError("Catalogue model identifiers must be unique and categories valid.")
        if any(not isinstance(row[key], str) for key in columns):
            raise DomainError("Malformed catalogue row.")
        if any(not row[key].strip() for key in columns if key != "annual_kwh"):
            raise DomainError("Catalogue identifiers and source fields cannot be empty.")
        seen.add(row["model_id"])
    if {row["category"] for row in rows} != set(CATEGORIES):
        raise DomainError("The catalogue must include refrigerators, dishwashers and washers.")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = _connect(db_path)
    try:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if tables:
            required = {"metadata", "users", "skills", "models", "customers", "appliances",
                        "jobs", "appointments", "estimates", "estimate_lines", "parts",
                        "reservations", "invoices", "movements", "audit", "requests"}
            if not required.issubset(tables) or connection.execute("PRAGMA application_id").fetchone()[0] != APP_ID:
                raise DomainError("Existing database is incompatible or incomplete; it was not changed.")
            if connection.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise DomainError("Unsupported database version; no migration was attempted.")
            metadata = dict(connection.execute("SELECT key,value FROM metadata").fetchall())
            if metadata.get("initialized") != "yes" or metadata.get("catalogue_sha256") != catalogue_hash:
                raise DomainError("Database initialization or catalogue fingerprint does not match.")
            if connection.execute("SELECT COUNT(*) FROM models").fetchone()[0] != len(rows):
                raise DomainError("The existing database catalogue is incomplete.")
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise DomainError("The database has broken references; it was not changed.")
            return
        schema = (Path(__file__).with_name("schema.sql")).read_text(encoding="utf-8")
        connection.executescript("BEGIN IMMEDIATE;\n" + schema)
        connection.executemany(
            "INSERT INTO models VALUES (?,?,?,?,?,?,?,?)",
            [tuple(row[key] for key in columns) for row in rows],
        )
        seeded_users = [
            (1, "manager", "Demo Manager", "manager"),
            (2, "dispatcher", "Demo Dispatcher", "dispatcher"),
            (3, "parts", "Demo Parts Coordinator", "inventory"),
            (4, "tech_cold", "Demo Refrigeration Technician", "technician"),
            (5, "tech_wet", "Demo Laundry / Dishwasher Technician", "technician"),
        ]
        for record in seeded_users:
            connection.execute(
                "INSERT INTO users(id,username,display_name,role,password_hash) VALUES (?,?,?,?,?)",
                (*record, _password_hash(DEMO_PASSWORD)),
            )
        connection.executemany("INSERT INTO skills VALUES (?,?)", [(4, "refrigerator"), (5, "dishwasher"), (5, "washer")])
        for number, category in enumerate(CATEGORIES, 1):
            connection.execute("INSERT INTO customers VALUES (?,?)", (number, f"Demo Customer {number}"))
            model = min(row["model_id"] for row in rows if row["category"] == category)
            connection.execute("INSERT INTO appliances VALUES (?,?,?,?)", (number, number, model, f"DEMO-SERIAL-{number:03d}"))
        for number, (category, code, cents) in enumerate([
            ("refrigerator", "DEMO-REF", 2000),
            ("dishwasher", "DEMO-DISH", 1500),
            ("washer", "DEMO-WASH", 2500),
        ], 1):
            connection.execute("INSERT INTO parts VALUES (?,?,?,?,?,?)", (
                number, code, f"Generic demonstration {category} component", category, 15, cents))
            connection.execute("INSERT INTO movements(part_id,quantity,kind,reference,created_at) VALUES (?,15,'opening',?,?)", (
                number, "Simulated opening stock", _now()))
        connection.executemany("INSERT INTO metadata VALUES (?,?)", [
            ("catalogue_sha256", catalogue_hash), ("initialized", "yes"),
            ("appointment_timezone", "America/New_York"), ("currency", "USD"),
        ])
        connection.commit()
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        connection.close()


class ServiceDesk:
    def __init__(self, db_path):
        self.db_path = Path(db_path)
        if not self.db_path.is_file():
            raise DomainError("Database is not initialized.")
        with self._read() as db:
            if db.execute("PRAGMA application_id").fetchone()[0] != APP_ID:
                raise DomainError("This is not an appliance service database.")

    @contextmanager
    def _read(self):
        connection = _connect(self.db_path)
        try:
            connection.execute("BEGIN")
            yield connection
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    @staticmethod
    def _user(db, user_id):
        user_id = _integer(user_id, "User ID")
        row = db.execute("SELECT * FROM users WHERE id=? AND active=1", (user_id,)).fetchone()
        if row is None:
            raise DomainError("An active staff account is required.")
        return row

    def user(self, user_id):
        with self._read() as db:
            return _public_user(self._user(db, user_id))

    def authenticate(self, username, password):
        if not isinstance(username, str) or not isinstance(password, str) or len(password) > 512:
            return None
        with self._read() as db:
            row = db.execute("SELECT * FROM users WHERE username=? AND active=1", (username.strip(),)).fetchone()
            if row and _password_matches(password, row["password_hash"]):
                return _public_user(row)
        return None

    @staticmethod
    def _row(db, table, identity, label):
        # Table names are internal constants, never caller-controlled SQL.
        identity = _integer(identity, f"{label} ID")
        row = db.execute(f"SELECT * FROM {table} WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise DomainError(f"{label} was not found.")
        return row

    @staticmethod
    def _job(db, job_id):
        job_id = _integer(job_id, "Job ID")
        row = db.execute("""SELECT j.*,m.category FROM jobs j JOIN appliances a ON a.id=j.appliance_id
                            JOIN models m ON m.model_id=a.model_id WHERE j.id=?""", (job_id,)).fetchone()
        if row is None:
            raise DomainError("Service job was not found.")
        return row

    @staticmethod
    def _allowed_state(job, *states):
        if job["status"] not in states:
            raise DomainError(f"Job is {job['status']}; this action requires {', '.join(states)}.")

    @staticmethod
    def _approved(db, job_id):
        row = db.execute("SELECT * FROM estimates WHERE job_id=? AND status='approved'", (job_id,)).fetchone()
        if row is None:
            raise DomainError("An approved estimate is required.")
        return row

    @staticmethod
    def _authorize(db, actor, action, payload):
        if actor["role"] not in ROLES[action]:
            raise DomainError("Your staff role cannot perform this action.")
        if actor["role"] == "technician":
            job = ServiceDesk._job(db, payload.get("job_id"))
            if job["technician_id"] != actor["id"]:
                raise DomainError("Technicians may act only on their assigned jobs.")

    def execute(self, actor_id, action, payload, request_key):
        """Run one command atomically, with actor-scoped safe retry semantics."""
        if not isinstance(action, str) or action not in ROLES:
            raise DomainError("Unknown service operation.")
        if not isinstance(payload, dict) or any(not isinstance(key, str) for key in payload):
            raise DomainError("Operation details must be a JSON object with text keys.")
        request_key = _text(request_key, "Request key", 128)
        try:
            canonical = json.dumps({"action": action, "payload": payload}, sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise DomainError("Operation details must contain valid JSON values.") from exc
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        db = _connect(self.db_path)
        try:
            db.execute("BEGIN IMMEDIATE")
            actor = self._user(db, actor_id)
            self._authorize(db, actor, action, payload)
            previous = db.execute("SELECT * FROM requests WHERE actor_id=? AND request_key=?", (actor["id"], request_key)).fetchone()
            if previous:
                if previous["payload_hash"] != digest:
                    raise DomainError("That request key was already used for different details.")
                result = json.loads(previous["result_json"])
                db.commit()
                return result
            result = getattr(self, "_" + action)(db, actor, payload)
            db.execute("INSERT INTO audit(actor_id,action,entity_id,created_at,details) VALUES (?,?,?,?,?)", (
                actor["id"], action, result.get("id"), _now(), canonical))
            db.execute("INSERT INTO requests VALUES (?,?,?,?)", (actor["id"], request_key, digest, json.dumps(result, sort_keys=True)))
            db.commit()
            return result
        except sqlite3.IntegrityError as exc:
            db.rollback()
            raise DomainError("The operation conflicts with an existing record or database constraint.") from exc
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _create_customer(self, db, actor, payload):
        name = _text(payload.get("name"), "Customer name", 120)
        cursor = db.execute("INSERT INTO customers(name) VALUES (?)", (name,))
        return {"id": cursor.lastrowid}

    def _create_asset(self, db, actor, payload):
        customer = self._row(db, "customers", payload.get("customer_id"), "Customer")
        model_id = _text(payload.get("model_id"), "Model ID", 120)
        serial = _text(payload.get("serial"), "Serial number", 120)
        if not db.execute("SELECT 1 FROM models WHERE model_id=?", (model_id,)).fetchone():
            raise DomainError("Select an appliance model from the real-data catalogue.")
        if db.execute("SELECT 1 FROM appliances WHERE model_id=? AND serial=?", (model_id, serial)).fetchone():
            raise DomainError("This model and serial number are already registered.")
        cursor = db.execute("INSERT INTO appliances(customer_id,model_id,serial) VALUES (?,?,?)", (customer["id"], model_id, serial))
        return {"id": cursor.lastrowid}

    def _open_job(self, db, actor, payload):
        appliance = self._row(db, "appliances", payload.get("appliance_id"), "Appliance")
        issue = _text(payload.get("issue"), "Issue description", 2000)
        cursor = db.execute("INSERT INTO jobs(appliance_id,issue,created_at) VALUES (?,?,?)", (appliance["id"], issue, _now()))
        return {"id": cursor.lastrowid, "status": "new"}

    def _schedule(self, db, actor, payload):
        job = self._job(db, payload.get("job_id"))
        self._allowed_state(job, "new", "scheduled", "awaiting_approval", "approved")
        technician = self._user(db, payload.get("technician_id"))
        if technician["role"] != "technician" or not db.execute("SELECT 1 FROM skills WHERE user_id=? AND category=?", (technician["id"], job["category"])).fetchone():
            raise DomainError("Choose an active technician qualified for this appliance category.")
        try:
            start = datetime.fromisoformat(_text(payload.get("start_at"), "Appointment start", 32))
            end = datetime.fromisoformat(_text(payload.get("end_at"), "Appointment end", 32))
        except ValueError as exc:
            raise DomainError("Appointment times must be valid local ISO date-times.") from exc
        if start.tzinfo is not None or end.tzinfo is not None:
            raise DomainError("Enter America/New_York local times without a timezone offset.")
        if start.second or end.second or start.microsecond or end.microsecond:
            raise DomainError("Appointment times must use whole minutes.")
        minutes = (end - start).total_seconds() / 60
        if start.date() != end.date() or start.weekday() >= 5 or start.hour < 8 or (end.hour, end.minute) > (18, 0) or not 30 <= minutes <= 240:
            raise DomainError("Appointments must be 30–240 minutes on a weekday between 08:00 and 18:00.")
        start_at, end_at = start.isoformat(timespec="minutes"), end.isoformat(timespec="minutes")
        conflict = db.execute("""SELECT ap.id FROM appointments ap JOIN jobs j ON j.id=ap.job_id
            WHERE ap.status='active' AND ap.job_id!=? AND ap.start_at<? AND ap.end_at>?
            AND (ap.technician_id=? OR j.appliance_id=?) LIMIT 1""", (
            job["id"], end_at, start_at, technician["id"], job["appliance_id"])).fetchone()
        if conflict:
            raise DomainError("The technician or appliance already has an overlapping appointment.")
        db.execute("UPDATE appointments SET status='cancelled' WHERE job_id=? AND status='active'", (job["id"],))
        cursor = db.execute("INSERT INTO appointments(job_id,technician_id,start_at,end_at,status) VALUES (?,?,?,?,'active')", (job["id"], technician["id"], start_at, end_at))
        status = "scheduled" if job["status"] == "new" else job["status"]
        db.execute("UPDATE jobs SET technician_id=?,status=? WHERE id=?", (technician["id"], status, job["id"]))
        return {"id": cursor.lastrowid, "job_id": job["id"], "status": status}

    def _estimate(self, db, actor, payload):
        job = self._job(db, payload.get("job_id"))
        self._allowed_state(job, "scheduled", "awaiting_approval")
        labor = _integer(payload.get("labor_cents"), "Labor cents", 0, 1_000_000)
        diagnosis = _text(payload.get("diagnosis"), "Diagnosis", 2000)
        requested = payload.get("parts")
        if not isinstance(requested, list) or len(requested) > 20:
            raise DomainError("Parts must be a list containing at most 20 distinct items.")
        lines, seen = [], set()
        for item in requested:
            if not isinstance(item, dict):
                raise DomainError("Each estimate part must include a part ID and quantity.")
            part = self._row(db, "parts", item.get("part_id"), "Part")
            quantity = _integer(item.get("quantity"), "Part quantity", 1, 100)
            if part["id"] in seen:
                raise DomainError("Combine duplicate parts into one estimate line.")
            if part["category"] != job["category"]:
                raise DomainError("The demonstration part category must match the appliance category.")
            seen.add(part["id"])
            lines.append((part["id"], quantity, part["unit_cents"]))
        total = labor + sum(quantity * price for _, quantity, price in lines)
        if total > 1_000_000:
            raise DomainError("The demonstration estimate total cannot exceed 1,000,000 cents.")
        version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM estimates WHERE job_id=?", (job["id"],)).fetchone()[0]
        db.execute("UPDATE estimates SET status='superseded' WHERE job_id=? AND status='proposed'", (job["id"],))
        cursor = db.execute("INSERT INTO estimates(job_id,version,labor_cents,total_cents,diagnosis,status,created_at) VALUES (?,?,?,?,?,'proposed',?)", (
            job["id"], version, labor, total, diagnosis, _now()))
        estimate_id = cursor.lastrowid
        db.executemany("INSERT INTO estimate_lines(estimate_id,part_id,quantity,unit_cents) VALUES (?,?,?,?)", [(estimate_id, *line) for line in lines])
        db.execute("UPDATE jobs SET status='awaiting_approval' WHERE id=?", (job["id"],))
        return {"id": estimate_id, "job_id": job["id"], "version": version, "total_cents": total}

    def _approve(self, db, actor, payload):
        job = self._job(db, payload.get("job_id"))
        self._allowed_state(job, "awaiting_approval")
        estimate = self._row(db, "estimates", payload.get("estimate_id"), "Estimate")
        note = _text(payload.get("approval_note"), "Recorded demonstration acceptance", 1000)
        if estimate["job_id"] != job["id"] or estimate["status"] != "proposed":
            raise DomainError("Only this job's latest proposed estimate can be approved.")
        db.execute("UPDATE estimates SET status='approved',approval_note=?,approved_at=?,approved_by=? WHERE id=?", (note, _now(), actor["id"], estimate["id"]))
        db.execute("UPDATE jobs SET status='approved' WHERE id=?", (job["id"],))
        return {"id": estimate["id"], "job_id": job["id"], "status": "approved"}

    def _reserve_parts(self, db, actor, payload):
        job = self._job(db, payload.get("job_id"))
        self._allowed_state(job, "approved")
        estimate = self._approved(db, job["id"])
        lines = db.execute("SELECT * FROM estimate_lines WHERE estimate_id=?", (estimate["id"],)).fetchall()
        if db.execute("SELECT 1 FROM reservations WHERE job_id=?", (job["id"],)).fetchone():
            raise DomainError("Parts have already been reserved for this job.")
        for line in lines:
            available = db.execute("""SELECT on_hand-COALESCE((SELECT SUM(quantity) FROM reservations
                WHERE part_id=p.id AND status='held'),0) FROM parts p WHERE id=?""", (line["part_id"],)).fetchone()[0]
            if available < line["quantity"]:
                raise DomainError("Insufficient unreserved stock; no parts were reserved.")
        db.executemany("INSERT INTO reservations(job_id,part_id,quantity,status) VALUES (?,?,?,'held')", [(job["id"], line["part_id"], line["quantity"]) for line in lines])
        return {"id": job["id"], "reserved_units": sum(line["quantity"] for line in lines)}

    def _complete(self, db, actor, payload):
        job = self._job(db, payload.get("job_id"))
        self._allowed_state(job, "approved")
        notes = _text(payload.get("notes"), "Repair completion notes", 4000)
        estimate = self._approved(db, job["id"])
        required = {row["part_id"]: row["quantity"] for row in db.execute("SELECT * FROM estimate_lines WHERE estimate_id=?", (estimate["id"],))}
        held = {row["part_id"]: row["quantity"] for row in db.execute("SELECT * FROM reservations WHERE job_id=? AND status='held'", (job["id"],))}
        if held != required:
            raise DomainError("Reserve every part on the approved estimate before completing the repair.")
        for part_id, quantity in required.items():
            part = self._row(db, "parts", part_id, "Part")
            total_held = db.execute("SELECT COALESCE(SUM(quantity),0) FROM reservations WHERE part_id=? AND status='held'", (part_id,)).fetchone()[0]
            if part["on_hand"] < total_held:
                raise DomainError("Stock does not cover existing reservations; reconcile inventory first.")
            db.execute("UPDATE parts SET on_hand=on_hand-? WHERE id=?", (quantity, part_id))
            db.execute("INSERT INTO movements(part_id,quantity,kind,job_id,reference,created_at) VALUES (?,?,'consumption',?,?,?)", (
                part_id, -quantity, job["id"], "Demonstration repair completion", _now()))
        db.execute("UPDATE reservations SET status='consumed' WHERE job_id=? AND status='held'", (job["id"],))
        db.execute("UPDATE appointments SET status='completed' WHERE job_id=? AND status='active'", (job["id"],))
        db.execute("UPDATE jobs SET status='completed',notes=? WHERE id=?", (notes, job["id"]))
        return {"id": job["id"], "status": "completed"}

    def _invoice(self, db, actor, payload):
        job = self._job(db, payload.get("job_id"))
        self._allowed_state(job, "completed")
        estimate = self._approved(db, job["id"])
        cursor = db.execute("INSERT INTO invoices(job_id,estimate_id,total_cents,status,created_at) VALUES (?,?,?,'issued',?)", (
            job["id"], estimate["id"], estimate["total_cents"], _now()))
        db.execute("UPDATE jobs SET status='invoiced' WHERE id=?", (job["id"],))
        return {"id": cursor.lastrowid, "job_id": job["id"], "total_cents": estimate["total_cents"]}

    def _pay_invoice(self, db, actor, payload):
        invoice = self._row(db, "invoices", payload.get("invoice_id"), "Invoice")
        reference = _text(payload.get("reference"), "Mock payment reference", 200)
        if invoice["status"] != "issued":
            raise DomainError("This invoice already has a recorded mock payment.")
        db.execute("UPDATE invoices SET status='paid',payment_reference=?,paid_at=? WHERE id=?", (f"MOCK: {reference}", _now(), invoice["id"]))
        return {"id": invoice["id"], "status": "paid", "payment_kind": "mock"}

    def _cancel(self, db, actor, payload):
        job = self._job(db, payload.get("job_id"))
        self._allowed_state(job, "new", "scheduled", "awaiting_approval", "approved")
        reason = _text(payload.get("reason"), "Cancellation reason", 1000)
        db.execute("UPDATE reservations SET status='released' WHERE job_id=? AND status='held'", (job["id"],))
        db.execute("UPDATE appointments SET status='cancelled' WHERE job_id=? AND status='active'", (job["id"],))
        db.execute("UPDATE jobs SET status='cancelled',notes=? WHERE id=?", (reason, job["id"]))
        return {"id": job["id"], "status": "cancelled"}

    def _receive_stock(self, db, actor, payload):
        part = self._row(db, "parts", payload.get("part_id"), "Part")
        quantity = _integer(payload.get("quantity"), "Receipt quantity", 1, 10_000)
        reference = _text(payload.get("reference"), "Stock receipt reference", 200)
        db.execute("UPDATE parts SET on_hand=on_hand+? WHERE id=?", (quantity, part["id"]))
        cursor = db.execute("INSERT INTO movements(part_id,quantity,kind,reference,created_at) VALUES (?,?,'receipt',?,?)", (part["id"], quantity, reference, _now()))
        return {"id": cursor.lastrowid, "part_id": part["id"], "quantity": quantity}

    def snapshot(self, actor_id):
        """Read a consistent snapshot with technician record scoping."""
        with self._read() as db:
            actor = self._user(db, actor_id)
            def rows(sql, params=()):
                return [dict(row) for row in db.execute(sql, params)]
            result = {
                "models": rows("SELECT * FROM models ORDER BY category,brand,model_number,model_id"),
                "users": rows("SELECT id,username,display_name,role,active FROM users ORDER BY id"),
                "parts": rows("""SELECT p.*,COALESCE(SUM(CASE WHEN r.status='held' THEN r.quantity ELSE 0 END),0) AS reserved,
                    p.on_hand-COALESCE(SUM(CASE WHEN r.status='held' THEN r.quantity ELSE 0 END),0) AS available
                    FROM parts p LEFT JOIN reservations r ON r.part_id=p.id GROUP BY p.id ORDER BY p.id"""),
            }
            job_sql = """SELECT j.*,c.name AS customer_name,m.brand,m.model_number,m.category,a.serial,
                            a.customer_id,a.model_id,u.display_name AS technician_name
                         FROM jobs j JOIN appliances a ON a.id=j.appliance_id
                         JOIN customers c ON c.id=a.customer_id JOIN models m ON m.model_id=a.model_id
                         LEFT JOIN users u ON u.id=j.technician_id"""
            scoped = actor["role"] == "technician"
            result["jobs"] = rows(job_sql + (" WHERE j.technician_id=?" if scoped else "") + " ORDER BY j.id DESC", (actor["id"],) if scoped else ())
            job_ids = {row["id"] for row in result["jobs"]}
            asset_ids = {row["appliance_id"] for row in result["jobs"]}
            customer_ids = {row["customer_id"] for row in result["jobs"]}
            for table in ("customers", "appliances", "appointments", "estimates", "estimate_lines", "reservations", "invoices", "movements"):
                result[table] = rows(f"SELECT * FROM {table} ORDER BY id")
            if scoped:
                result["customers"] = [r for r in result["customers"] if r["id"] in customer_ids]
                result["appliances"] = [r for r in result["appliances"] if r["id"] in asset_ids]
                for table in ("appointments", "estimates", "reservations", "invoices"):
                    result[table] = [r for r in result[table] if r["job_id"] in job_ids]
                estimates = {r["id"] for r in result["estimates"]}
                result["estimate_lines"] = [r for r in result["estimate_lines"] if r["estimate_id"] in estimates]
                result["movements"] = [r for r in result["movements"] if r["job_id"] in job_ids]
            result["audit"] = rows("SELECT * FROM audit ORDER BY id DESC") if actor["role"] == "manager" else []
            result["skills"] = rows("SELECT * FROM skills ORDER BY user_id,category")
            return result

    def reconcile(self, actor_id):
        """Verify inventory, reservations and invoice arithmetic without changing data."""
        with self._read() as db:
            if self._user(db, actor_id)["role"] != "manager":
                raise DomainError("Only a manager can run reconciliation.")
            errors = []
            for row in db.execute("PRAGMA foreign_key_check"):
                errors.append(f"Foreign-key failure in {row[0]} row {row[1]}.")
            for part in db.execute("SELECT * FROM parts"):
                movement_balance = db.execute("SELECT COALESCE(SUM(quantity),0) FROM movements WHERE part_id=?", (part["id"],)).fetchone()[0]
                held = db.execute("SELECT COALESCE(SUM(quantity),0) FROM reservations WHERE part_id=? AND status='held'", (part["id"],)).fetchone()[0]
                if part["on_hand"] != movement_balance:
                    errors.append(f"Part {part['id']}: on-hand stock differs from movement balance.")
                if held > part["on_hand"]:
                    errors.append(f"Part {part['id']}: held reservations exceed on-hand stock.")
            for estimate in db.execute("SELECT * FROM estimates"):
                line_total = db.execute("SELECT COALESCE(SUM(quantity*unit_cents),0) FROM estimate_lines WHERE estimate_id=?", (estimate["id"],)).fetchone()[0]
                if estimate["total_cents"] != estimate["labor_cents"] + line_total:
                    errors.append(f"Estimate {estimate['id']}: amount does not match its lines and labor.")
                if estimate["status"] == "approved" and (not estimate["approval_note"] or not estimate["approved_at"] or not estimate["approved_by"]):
                    errors.append(f"Estimate {estimate['id']}: approval evidence is missing.")
            for reservation in db.execute("SELECT r.*,j.status AS job_status FROM reservations r JOIN jobs j ON j.id=r.job_id"):
                line = db.execute("""SELECT l.quantity FROM estimate_lines l JOIN estimates e ON e.id=l.estimate_id
                    WHERE e.job_id=? AND e.status='approved' AND l.part_id=?""", (reservation["job_id"], reservation["part_id"])).fetchone()
                if not line or line[0] != reservation["quantity"]:
                    errors.append(f"Reservation {reservation['id']}: does not match the approved estimate.")
                expected_states = {"held": {"approved"}, "consumed": {"completed", "invoiced"}, "released": {"cancelled"}}
                if reservation["job_status"] not in expected_states[reservation["status"]]:
                    errors.append(f"Reservation {reservation['id']}: status conflicts with its job.")
                movement = db.execute("SELECT quantity FROM movements WHERE kind='consumption' AND job_id=? AND part_id=?", (reservation["job_id"], reservation["part_id"])).fetchone()
                if reservation["status"] == "consumed":
                    if movement is None or movement[0] != -reservation["quantity"]:
                        errors.append(f"Reservation {reservation['id']}: consumption movement is missing or incorrect.")
                elif movement is not None:
                    errors.append(f"Reservation {reservation['id']}: has an unexpected consumption movement.")
            for movement in db.execute("SELECT * FROM movements WHERE kind='consumption'"):
                matching = db.execute("SELECT 1 FROM reservations WHERE job_id=? AND part_id=? AND quantity=? AND status='consumed'", (
                    movement["job_id"], movement["part_id"], -movement["quantity"])).fetchone()
                if not matching:
                    errors.append(f"Movement {movement['id']}: has no matching consumed reservation.")
            for job in db.execute("SELECT * FROM jobs"):
                appointments = db.execute("SELECT * FROM appointments WHERE job_id=? AND status='active'", (job["id"],)).fetchall()
                if job["status"] in {"scheduled", "awaiting_approval", "approved"}:
                    if len(appointments) != 1 or appointments[0]["technician_id"] != job["technician_id"]:
                        errors.append(f"Job {job['id']}: active appointment does not match its assignment.")
                elif appointments:
                    errors.append(f"Job {job['id']}: has an active appointment in an incompatible state.")
                if job["status"] in {"approved", "completed", "invoiced"}:
                    estimate = db.execute("SELECT id FROM estimates WHERE job_id=? AND status='approved'", (job["id"],)).fetchone()
                    if not estimate:
                        errors.append(f"Job {job['id']}: approved estimate missing.")
                    elif job["status"] in {"completed", "invoiced"}:
                        required = {r["part_id"]: r["quantity"] for r in db.execute("SELECT * FROM estimate_lines WHERE estimate_id=?", (estimate[0],))}
                        consumed = {r["part_id"]: r["quantity"] for r in db.execute("SELECT * FROM reservations WHERE job_id=? AND status='consumed'", (job["id"],))}
                        if required != consumed:
                            errors.append(f"Job {job['id']}: completed repair parts do not match its approved estimate.")
                has_invoice = db.execute("SELECT 1 FROM invoices WHERE job_id=?", (job["id"],)).fetchone() is not None
                if (job["status"] == "invoiced") != has_invoice:
                    errors.append(f"Job {job['id']}: invoice existence conflicts with job state.")
            for invoice in db.execute("""SELECT i.*,e.total_cents AS estimate_total,e.job_id AS estimate_job,e.status AS estimate_status
                                          FROM invoices i JOIN estimates e ON e.id=i.estimate_id"""):
                if invoice["total_cents"] != invoice["estimate_total"] or invoice["job_id"] != invoice["estimate_job"] or invoice["estimate_status"] != "approved":
                    errors.append(f"Invoice {invoice['id']}: does not match its approved estimate.")
                if invoice["status"] == "paid" and (not invoice["paid_at"] or not invoice["payment_reference"].startswith("MOCK: ")):
                    errors.append(f"Invoice {invoice['id']}: mock payment evidence is missing.")
            return {"ok": not errors, "errors": errors}
