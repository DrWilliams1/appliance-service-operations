"""Behavioral controls using a tiny, explicitly fictional catalogue fixture.

These tests exercise transactions and access boundaries; they do not claim to
validate manufacturer compatibility or real repair outcomes.
"""
import csv
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

from core import DomainError, ServiceDesk, initialize


class ServiceCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "test.sqlite3"
        self.catalogue = Path(self.tmp.name) / "models.csv"
        fields = "model_id category brand model_number annual_kwh source_dataset source_id source_url".split()
        with self.catalogue.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            for i, category in enumerate(("refrigerator", "dishwasher", "washer"), 1):
                writer.writerow(dict(zip(fields, (
                    f"fixture:{i}", category, "TEST FIXTURE", f"TEST-{i}",
                    "300", "fixture", str(i), "https://example.invalid/test-only",
                ))))
        initialize(self.db, self.catalogue)
        self.desk = ServiceDesk(self.db)
        self.users = {}
        for name in ("manager", "dispatcher", "parts", "tech_cold", "tech_wet"):
            user = self.desk.authenticate(name, "DemoService2026!")
            self.assertIsNotNone(user)
            self.users[name] = user["id"]
        self.manager = self.users["manager"]
        snap = self.desk.snapshot(self.manager)
        models = {x["model_id"]: x["category"] for x in snap["models"]}
        self.assets = {models[a["model_id"]]: a["id"] for a in snap["appliances"]}
        self.parts = {p["category"]: p["id"] for p in snap["parts"]}

    def run_action(self, action, payload, actor="manager", key=None):
        return self.desk.execute(self.users[actor], action, payload, key or str(uuid.uuid4()))

    def sql(self, query, params=()):
        with sqlite3.connect(self.db) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def row(self, table, identity):
        return self.sql(f"SELECT * FROM {table} WHERE id=?", (identity,))[0]

    def extra_asset(self, category="refrigerator"):
        return self.run_action("create_asset", {
            "customer_id": 1,
            "model_id": {"refrigerator": "fixture:1", "dishwasher": "fixture:2", "washer": "fixture:3"}[category],
            "serial": "TEST-" + uuid.uuid4().hex,
        })["id"]

    def job(self, category="refrigerator", asset_id=None):
        return self.run_action("open_job", {
            "appliance_id": asset_id or self.assets[category],
            "issue": "Demonstration fault description for a synthetic test job",
        })["id"]

    def schedule(self, job, start="2026-12-07T09:00", end="2026-12-07T10:00", tech="tech_cold"):
        return self.run_action("schedule", {
            "job_id": job, "technician_id": self.users[tech],
            "start_at": start, "end_at": end,
        })

    def estimate(self, job, category="refrigerator", quantity=1, labor=5000, parts=None):
        lines = [{"part_id": self.parts[category], "quantity": quantity}] if parts is None else parts
        return self.run_action("estimate", {
            "job_id": job, "labor_cents": labor, "parts": lines,
            "diagnosis": "Synthetic bench diagnosis; no actual product defect asserted",
        })["id"]

    def approved(self, quantity=1, start="2026-12-07T09:00", end="2026-12-07T10:00", asset_id=None, parts=None):
        job = self.job(asset_id=asset_id)
        self.schedule(job, start, end)
        estimate = self.estimate(job, quantity=quantity, parts=parts)
        self.run_action("approve", {"job_id": job, "estimate_id": estimate, "approval_note": "DEMO customer acceptance recorded"})
        return job, estimate


class CoreBehaviorTests(ServiceCase):
    def test_initialization_is_idempotent_and_passwords_are_not_exposed(self):
        before = self.desk.snapshot(self.manager)
        initialize(self.db, self.catalogue)
        after = self.desk.snapshot(self.manager)
        for table in ("users", "models", "customers", "appliances", "parts", "movements"):
            self.assertEqual(before[table], after[table])
        self.assertIsNone(self.desk.authenticate("manager", "incorrect"))
        self.assertNotIn("DemoService2026!", json.dumps(after))
        for user in after["users"]:
            self.assertNotIn("password_hash", user)
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_adjacent_appointments_allowed_but_overlap_rolls_back(self):
        first = self.job()
        second = self.job(asset_id=self.extra_asset())
        self.schedule(first)
        before = self.desk.snapshot(self.manager)
        with self.assertRaises(DomainError):
            self.schedule(second, "2026-12-07T09:30", "2026-12-07T10:30")
        after = self.desk.snapshot(self.manager)
        self.assertEqual(before["appointments"], after["appointments"])
        self.assertEqual(before["audit"], after["audit"])
        self.assertEqual("new", self.row("jobs", second)["status"])
        self.schedule(second, "2026-12-07T10:00", "2026-12-07T11:00")
        self.assertEqual(2, len(self.sql("SELECT * FROM appointments WHERE status='active'")))

    def test_failed_reschedule_preserves_original_booking(self):
        first = self.job()
        second = self.job(asset_id=self.extra_asset())
        self.schedule(first)
        self.schedule(second, "2026-12-07T11:00", "2026-12-07T12:00")
        before = self.sql("SELECT * FROM appointments ORDER BY id")
        with self.assertRaises(DomainError):
            self.schedule(second, "2026-12-07T09:30", "2026-12-07T10:30")
        self.assertEqual(before, self.sql("SELECT * FROM appointments ORDER BY id"))

    def test_same_appliance_cannot_be_booked_with_two_technicians_at_once(self):
        self.sql("INSERT INTO users(username,display_name,role,password_hash) SELECT 'tech_extra','TEST extra technician','technician',password_hash FROM users WHERE username='tech_cold'")
        extra = self.sql("SELECT id FROM users WHERE username='tech_extra'")[0]["id"]
        self.sql("INSERT INTO skills(user_id,category) VALUES (?,'refrigerator')", (extra,))
        self.users["tech_extra"] = extra
        first, second = self.job(), self.job()
        self.schedule(first)
        with self.assertRaises(DomainError):
            self.schedule(second, tech="tech_extra")
        self.assertEqual("new", self.row("jobs", second)["status"])
        self.assertEqual(1, len(self.sql("SELECT * FROM appointments WHERE status='active'")))

    def test_reassigned_technician_cannot_replay_an_old_authorized_command(self):
        self.sql("INSERT INTO users(username,display_name,role,password_hash) SELECT 'tech_extra','TEST extra technician','technician',password_hash FROM users WHERE username='tech_cold'")
        extra = self.sql("SELECT id FROM users WHERE username='tech_extra'")[0]["id"]
        self.sql("INSERT INTO skills(user_id,category) VALUES (?,'refrigerator')", (extra,))
        self.users["tech_extra"] = extra
        job = self.job()
        self.schedule(job)
        payload = {"job_id": job, "labor_cents": 5000, "parts": [], "diagnosis": "DEMO diagnosis"}
        self.run_action("estimate", payload, actor="tech_cold", key="before-reassignment")
        self.schedule(job, tech="tech_extra")
        with self.assertRaises(DomainError):
            self.run_action("estimate", payload, actor="tech_cold", key="before-reassignment")
        self.assertEqual([], self.desk.snapshot(self.users["tech_cold"])["jobs"])

    def test_skills_hours_weekends_duration_and_offsets_are_enforced(self):
        job = self.job()
        for start, end, tech in [
            ("2026-12-07T09:00", "2026-12-07T10:00", "tech_wet"),
            ("2026-12-07T07:30", "2026-12-07T08:30", "tech_cold"),
            ("2026-12-07T17:30", "2026-12-07T18:30", "tech_cold"),
            ("2026-12-06T09:00", "2026-12-06T10:00", "tech_cold"),
            ("2026-12-07T09:00", "2026-12-07T09:15", "tech_cold"),
            ("2026-12-07T09:00", "2026-12-07T14:00", "tech_cold"),
            ("2026-12-07T09:00+00:00", "2026-12-07T10:00+00:00", "tech_cold"),
        ]:
            with self.subTest(start=start, tech=tech):
                with self.assertRaises(DomainError):
                    self.schedule(job, start, end, tech)
        self.assertEqual([], self.sql("SELECT * FROM appointments"))

    def test_estimate_revisions_only_latest_can_be_approved(self):
        job = self.job()
        self.schedule(job)
        old = self.estimate(job, labor=5000)
        current = self.estimate(job, labor=6000)
        self.assertEqual("superseded", self.row("estimates", old)["status"])
        self.assertEqual(2, self.row("estimates", current)["version"])
        with self.assertRaises(DomainError):
            self.run_action("approve", {"job_id": job, "estimate_id": old, "approval_note": "stale"})
        self.run_action("approve", {"job_id": job, "estimate_id": current, "approval_note": "DEMO accepts latest"})
        with self.assertRaises(DomainError):
            self.estimate(job, labor=1)
        self.assertEqual(8000, self.row("estimates", current)["total_cents"])

    def test_invoice_uses_approved_prices_after_catalogue_price_changes(self):
        job, estimate = self.approved(quantity=2)
        original = self.row("estimates", estimate)["total_cents"]
        self.sql("UPDATE parts SET unit_cents=9999 WHERE id=?", (self.parts["refrigerator"],))
        self.run_action("reserve_parts", {"job_id": job}, actor="parts")
        self.run_action("complete", {"job_id": job, "notes": "DEMO repair complete"}, actor="tech_cold")
        invoice = self.run_action("invoice", {"job_id": job}, actor="dispatcher")["id"]
        self.assertEqual(9000, original)
        self.assertEqual(original, self.row("invoices", invoice)["total_cents"])
        with self.assertRaises(DomainError):
            self.run_action("invoice", {"job_id": job})
        self.assertEqual(1, len(self.sql("SELECT * FROM invoices")))
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_reserved_stock_is_held_then_consumed_once(self):
        job, _ = self.approved(quantity=3)
        part = self.parts["refrigerator"]
        self.run_action("reserve_parts", {"job_id": job}, actor="parts")
        self.assertEqual(15, self.row("parts", part)["on_hand"])
        self.assertEqual(3, self.sql("SELECT SUM(quantity) AS n FROM reservations WHERE status='held'")[0]["n"])
        with self.assertRaises(DomainError):
            self.run_action("reserve_parts", {"job_id": job}, actor="parts")
        result = self.run_action("complete", {"job_id": job, "notes": "DEMO done"}, actor="tech_cold", key="complete-once")
        repeat = self.run_action("complete", {"job_id": job, "notes": "DEMO done"}, actor="tech_cold", key="complete-once")
        self.assertEqual(result, repeat)
        self.assertEqual(12, self.row("parts", part)["on_hand"])
        self.assertEqual("consumed", self.sql("SELECT * FROM reservations WHERE job_id=?", (job,))[0]["status"])
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_completion_without_reservation_rejects_without_any_side_effect(self):
        job, _ = self.approved()
        before = self.desk.snapshot(self.manager)
        with self.assertRaises(DomainError):
            self.run_action("complete", {"job_id": job, "notes": "too soon"}, actor="tech_cold")
        after = self.desk.snapshot(self.manager)
        for table in ("parts", "movements", "reservations", "jobs", "audit"):
            self.assertEqual(before[table], after[table])

    def test_insufficient_second_part_does_not_partially_reserve_first_part(self):
        self.sql("INSERT INTO parts(code,name,category,on_hand,unit_cents) VALUES ('TEST-SECOND','TEST second component','refrigerator',0,1200)")
        extra = self.sql("SELECT id FROM parts WHERE code='TEST-SECOND'")[0]["id"]
        job, _ = self.approved(parts=[
            {"part_id": self.parts["refrigerator"], "quantity": 2},
            {"part_id": extra, "quantity": 1},
        ])
        before = self.desk.snapshot(self.manager)
        with self.assertRaises(DomainError):
            self.run_action("reserve_parts", {"job_id": job}, actor="parts")
        after = self.desk.snapshot(self.manager)
        for table in ("parts", "reservations", "movements", "audit"):
            self.assertEqual(before[table], after[table])
        self.run_action("receive_stock", {"part_id": extra, "quantity": 1, "reference": "TEST receipt"}, actor="parts")
        self.run_action("reserve_parts", {"job_id": job}, actor="parts")
        self.assertEqual(2, len(self.sql("SELECT * FROM reservations WHERE job_id=? AND status='held'", (job,))))
        self.run_action("complete", {"job_id": job, "notes": "DEMO repair"}, actor="tech_cold")
        self.assertEqual(13, self.row("parts", self.parts["refrigerator"])["on_hand"])
        self.assertEqual(0, self.row("parts", extra)["on_hand"])
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_cancellation_releases_reservations_and_keeps_stock(self):
        job, _ = self.approved(quantity=4)
        self.run_action("reserve_parts", {"job_id": job}, actor="parts")
        self.run_action("cancel", {"job_id": job, "reason": "DEMO customer cancellation"}, actor="dispatcher")
        self.assertEqual(15, self.row("parts", self.parts["refrigerator"])["on_hand"])
        self.assertEqual("released", self.sql("SELECT * FROM reservations WHERE job_id=?", (job,))[0]["status"])
        self.assertEqual("cancelled", self.row("jobs", job)["status"])
        with self.assertRaises(DomainError):
            self.run_action("complete", {"job_id": job, "notes": "invalid"})
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_labor_only_job_can_complete_without_part_reservation(self):
        job, _ = self.approved(parts=[])
        self.run_action("complete", {"job_id": job, "notes": "DEMO labor-only service"}, actor="tech_cold")
        invoice = self.run_action("invoice", {"job_id": job})["id"]
        self.assertEqual(5000, self.row("invoices", invoice)["total_cents"])
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_two_concurrent_reservations_cannot_allocate_the_same_stock(self):
        first, _ = self.approved(quantity=15)
        second, _ = self.approved(quantity=15, asset_id=self.extra_asset(), start="2026-12-07T10:00", end="2026-12-07T11:00")
        barrier = threading.Barrier(2)
        def reserve(job):
            barrier.wait(timeout=10)
            try:
                ServiceDesk(self.db).execute(self.users["parts"], "reserve_parts", {"job_id": job}, f"race-{job}")
                return "reserved"
            except DomainError:
                return "rejected"
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(reserve, (first, second)))
        self.assertCountEqual(["reserved", "rejected"], results)
        self.assertEqual(15, self.sql("SELECT SUM(quantity) AS n FROM reservations WHERE status='held'")[0]["n"])
        self.assertEqual(15, self.row("parts", self.parts["refrigerator"])["on_hand"])
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_exact_retry_is_one_mutation_and_changed_payload_or_action_rejects(self):
        payload = {"part_id": self.parts["refrigerator"], "quantity": 3, "reference": "DEMO delivery"}
        first = self.run_action("receive_stock", payload, actor="parts", key="stock-retry")
        second = self.run_action("receive_stock", payload, actor="parts", key="stock-retry")
        self.assertEqual(first, second)
        self.assertEqual(18, self.row("parts", self.parts["refrigerator"])["on_hand"])
        with self.assertRaises(DomainError):
            self.run_action("receive_stock", dict(payload, quantity=4), actor="parts", key="stock-retry")
        with self.assertRaises(DomainError):
            self.run_action("reserve_parts", {"job_id": 999}, actor="parts", key="stock-retry")
        self.assertEqual(18, self.row("parts", self.parts["refrigerator"])["on_hand"])

    def test_idempotency_is_actor_scoped_but_current_permissions_are_rechecked(self):
        payload = {"part_id": self.parts["refrigerator"], "quantity": 1, "reference": "DEMO receipt"}
        self.run_action("receive_stock", payload, actor="parts", key="same-key")
        self.run_action("receive_stock", payload, actor="manager", key="same-key")
        self.assertEqual(17, self.row("parts", self.parts["refrigerator"])["on_hand"])
        self.sql("UPDATE users SET role='dispatcher' WHERE id=?", (self.users["parts"],))
        with self.assertRaises(DomainError):
            self.run_action("receive_stock", payload, actor="parts", key="same-key")

    def test_technician_cannot_access_or_mutate_other_technician_jobs(self):
        cold_job = self.job()
        wet_job = self.job(category="washer")
        self.schedule(cold_job)
        self.schedule(wet_job, tech="tech_wet")
        visible = self.desk.snapshot(self.users["tech_wet"])
        self.assertEqual([wet_job], [j["id"] for j in visible["jobs"]])
        self.assertEqual([], visible["audit"])
        for action, payload in [
            ("estimate", {"job_id": cold_job, "labor_cents": 100, "parts": [], "diagnosis": "wrong tech"}),
            ("complete", {"job_id": cold_job, "notes": "wrong tech"}),
            ("approve", {"job_id": cold_job, "estimate_id": 1, "approval_note": "not allowed"}),
            ("receive_stock", {"part_id": self.parts["washer"], "quantity": 1, "reference": "not allowed"}),
        ]:
            with self.subTest(action=action):
                with self.assertRaises(DomainError):
                    self.run_action(action, payload, actor="tech_wet")

    def test_mock_payment_is_recorded_only_once(self):
        job, _ = self.approved(parts=[])
        self.run_action("complete", {"job_id": job, "notes": "DEMO labor"})
        invoice = self.run_action("invoice", {"job_id": job})["id"]
        payload = {"invoice_id": invoice, "reference": "MOCK-TEST-001"}
        first = self.run_action("pay_invoice", payload, actor="dispatcher", key="pay-once")
        again = self.run_action("pay_invoice", payload, actor="dispatcher", key="pay-once")
        self.assertEqual(first, again)
        self.assertEqual("paid", self.row("invoices", invoice)["status"])
        with self.assertRaises(DomainError):
            self.run_action("pay_invoice", payload, actor="dispatcher")
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_invalid_quantities_and_missing_fields_do_not_change_stock(self):
        for value in (True, False, 1.5, "2", 0, -1, 10001):
            with self.subTest(value=value):
                with self.assertRaises(DomainError):
                    self.run_action("receive_stock", {"part_id": self.parts["refrigerator"], "quantity": value, "reference": "DEMO"})
        for action in ("open_job", "schedule", "estimate", "approve", "receive_stock"):
            with self.subTest(missing=action):
                with self.assertRaises(DomainError):
                    self.run_action(action, {})
        self.assertEqual(15, self.row("parts", self.parts["refrigerator"])["on_hand"])
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_parts_category_mismatch_and_duplicate_lines_are_rejected(self):
        job = self.job()
        self.schedule(job)
        for lines in (
            [{"part_id": self.parts["washer"], "quantity": 1}],
            [{"part_id": self.parts["refrigerator"], "quantity": 1}] * 2,
        ):
            with self.assertRaises(DomainError):
                self.estimate(job, parts=lines)
        self.assertEqual([], self.sql("SELECT * FROM estimates"))

    def test_reconciliation_detects_stock_corruption_and_is_manager_only(self):
        self.sql("UPDATE parts SET on_hand=on_hand+1 WHERE id=?", (self.parts["refrigerator"],))
        report = self.desk.reconcile(self.manager)
        self.assertFalse(report["ok"])
        self.assertTrue(report["errors"])
        with self.assertRaises(DomainError):
            self.desk.reconcile(self.users["parts"])

    def test_database_rejects_edits_to_approved_financial_and_audit_history(self):
        job, estimate = self.approved()
        self.run_action("reserve_parts", {"job_id": job})
        self.run_action("complete", {"job_id": job, "notes": "DEMO done"})
        self.run_action("invoice", {"job_id": job})
        for statement in (
            "UPDATE estimates SET total_cents=1 WHERE status='approved'",
            "DELETE FROM estimate_lines",
            "UPDATE invoices SET total_cents=1",
            "DELETE FROM audit",
            "UPDATE movements SET quantity=99",
        ):
            with self.subTest(statement=statement):
                with self.assertRaises(sqlite3.IntegrityError):
                    self.sql(statement)
        self.assertEqual(7000, self.row("estimates", estimate)["total_cents"])
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_initialize_refuses_an_unrelated_existing_database_without_erasing_it(self):
        other = Path(self.tmp.name) / "unrelated.sqlite3"
        with sqlite3.connect(other) as db:
            db.execute("CREATE TABLE original_data(value TEXT)")
            db.execute("INSERT INTO original_data VALUES ('keep me')")
        with self.assertRaises(DomainError):
            initialize(other, self.catalogue)
        with sqlite3.connect(other) as db:
            self.assertEqual([("keep me",)], db.execute("SELECT value FROM original_data").fetchall())


if __name__ == "__main__":
    unittest.main()
