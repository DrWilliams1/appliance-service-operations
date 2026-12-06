"""HTTP workflow and security tests; these are not browser automation tests."""
import csv
import io
import unittest
import uuid

from werkzeug.datastructures import MultiDict

from app import create_app
from test_core import ServiceCase


class WebBehaviorTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": str(self.db),
            "MODEL_CSV": str(self.catalogue),
            "SECRET_KEY": "test-session-key-not-for-deployment",
        })
        self.client = self.app.test_client()

    def csrf(self):
        with self.client.session_transaction() as session:
            return session["csrf_token"]

    def login(self, username="manager"):
        self.client.get("/login")
        response = self.client.post("/login", data={
            "username": username, "password": "DemoService2026!", "csrf_token": self.csrf(),
        })
        self.assertIn(response.status_code, (302, 303))
        return response

    def post_action(self, action, fields, key=None, follow=True):
        data = MultiDict(fields)
        data["csrf_token"] = self.csrf()
        data["request_key"] = key or str(uuid.uuid4())
        return self.client.post("/action/" + action, data=data, follow_redirects=follow)

    def test_anonymous_pages_redirect_to_login_and_bad_password_does_not_authenticate(self):
        response = self.client.get("/")
        self.assertIn(response.status_code, (302, 303))
        self.assertIn("/login", response.location)
        self.client.get("/login")
        self.client.post("/login", data={"username": "manager", "password": "wrong", "csrf_token": self.csrf()})
        with self.client.session_transaction() as session:
            self.assertFalse(session.get("user_id"))
        self.assertIn(self.client.get("/view/jobs").status_code, (302, 303))

    def test_login_rotates_csrf_and_cookie_has_basic_protection(self):
        self.client.get("/login")
        before = self.csrf()
        response = self.login()
        self.assertNotEqual(before, self.csrf())
        cookie = response.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        response = self.client.get("/")
        self.assertEqual("nosniff", response.headers.get("X-Content-Type-Options"))
        self.assertIn("Content-Security-Policy", response.headers)

    def test_missing_and_stale_csrf_reject_mutations_and_logout_requires_post(self):
        self.client.get("/login")
        old = self.csrf()
        self.login()
        payload = {"part_id": self.parts["refrigerator"], "quantity": "4", "reference": "DEMO", "request_key": "badcsrf"}
        for token in (None, old, "forged"):
            data = dict(payload)
            if token is not None:
                data["csrf_token"] = token
            response = self.client.post("/action/receive_stock", data=data)
            self.assertIn(response.status_code, (400, 403))
        self.assertEqual(15, self.row("parts", self.parts["refrigerator"])["on_hand"])
        self.assertIn(self.client.get("/logout").status_code, (404, 405))
        response = self.client.post("/logout", data={"csrf_token": self.csrf()})
        self.assertIn(response.status_code, (302, 303))
        self.assertIn(self.client.get("/").status_code, (302, 303))

    def test_all_staff_can_render_allowed_workspaces(self):
        for username in ("manager", "dispatcher", "parts", "tech_cold", "tech_wet"):
            self.client = self.app.test_client()
            self.login(username)
            for path in ("/", "/view/jobs", "/view/catalog", "/view/assets", "/view/schedule", "/view/parts"):
                with self.subTest(user=username, path=path):
                    response = self.client.get(path, follow_redirects=True)
                    self.assertEqual(200, response.status_code)
                    self.assertNotIn(b"Traceback", response.data)
            reports = self.client.get("/view/reports")
            self.assertEqual(200 if username == "manager" else 403, reports.status_code)

    def test_http_stock_retry_and_payload_conflict_do_not_double_receive(self):
        self.login("parts")
        fields = {"part_id": str(self.parts["refrigerator"]), "quantity": "3", "reference": "DEMO receipt"}
        self.assertEqual(200, self.post_action("receive_stock", fields, key="http-retry").status_code)
        self.assertEqual(200, self.post_action("receive_stock", fields, key="http-retry").status_code)
        self.post_action("receive_stock", dict(fields, quantity="4"), key="http-retry")
        self.assertEqual(18, self.row("parts", self.parts["refrigerator"])["on_hand"])
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_forged_role_in_session_does_not_grant_manager_commands(self):
        self.login("parts")
        with self.client.session_transaction() as session:
            session["role"] = "manager"
        before = len(self.sql("SELECT * FROM customers"))
        response = self.post_action("create_customer", {"name": "Unauthorized customer"})
        self.assertLess(response.status_code, 500)
        self.assertEqual(before, len(self.sql("SELECT * FROM customers")))
        self.assertEqual(403, self.client.get("/view/reports").status_code)

    def test_current_database_role_is_applied_to_existing_session(self):
        self.login("manager")
        self.sql("UPDATE users SET role='technician' WHERE id=?", (self.manager,))
        self.post_action("receive_stock", {"part_id": self.parts["refrigerator"], "quantity": "2", "reference": "DEMO"})
        self.assertEqual(15, self.row("parts", self.parts["refrigerator"])["on_hand"])
        self.assertEqual(403, self.client.get("/view/reports").status_code)

    def test_technician_detail_access_tracks_assignment(self):
        cold = self.job()
        wet = self.job(category="washer")
        self.schedule(cold)
        self.schedule(wet, tech="tech_wet")
        self.login("tech_cold")
        self.assertEqual(200, self.client.get(f"/jobs/{cold}").status_code)
        self.assertEqual(404, self.client.get(f"/jobs/{wet}").status_code)
        self.assertEqual(404, self.client.get("/jobs/99999").status_code)
        self.post_action("estimate", {"job_id": wet, "labor_amount": "10.00", "diagnosis": "Unauthorized"})
        self.assertEqual([], self.sql("SELECT * FROM estimates"))

    def test_full_http_job_workflow_preserves_approved_price_and_stock(self):
        self.login()
        self.post_action("open_job", {"appliance_id": self.assets["refrigerator"], "issue": "DEMO service request"})
        job = self.sql("SELECT id FROM jobs ORDER BY id DESC")[0]["id"]
        self.post_action("schedule", {"job_id": job, "technician_id": self.users["tech_cold"], "start_at": "2026-12-07T09:00", "end_at": "2026-12-07T10:00"})
        self.post_action("estimate", MultiDict([
            ("job_id", str(job)), ("labor_amount", "50.25"), ("diagnosis", "DEMO diagnosis"),
            ("part_id", str(self.parts["refrigerator"])), ("quantity", "2"),
            ("part_id", str(self.parts["washer"])), ("quantity", "0"),
        ]))
        estimate = self.sql("SELECT * FROM estimates WHERE job_id=?", (job,))[0]
        self.assertEqual(9025, estimate["total_cents"])
        self.post_action("approve", {"job_id": job, "estimate_id": estimate["id"], "approval_note": "DEMO customer acceptance"})
        self.post_action("reserve_parts", {"job_id": job})
        self.post_action("complete", {"job_id": job, "notes": "DEMO completed service"})
        self.post_action("invoice", {"job_id": job})
        invoice = self.sql("SELECT * FROM invoices WHERE job_id=?", (job,))[0]
        self.assertEqual(9025, invoice["total_cents"])
        self.post_action("pay_invoice", {"invoice_id": invoice["id"], "reference": "MOCK-WEB-001"})
        self.assertEqual("paid", self.row("invoices", invoice["id"])["status"])
        self.assertEqual(13, self.row("parts", self.parts["refrigerator"])["on_hand"])
        self.assertEqual("invoiced", self.row("jobs", job)["status"])
        self.assertTrue(self.desk.reconcile(self.manager)["ok"])

    def test_invalid_form_numbers_fail_without_partial_estimates(self):
        job = self.job()
        self.schedule(job)
        self.login()
        for amount in ("NaN", "Infinity", "-1", "1.001", "1e3", ""):
            with self.subTest(amount=amount):
                response = self.post_action("estimate", {"job_id": job, "labor_amount": amount, "diagnosis": "DEMO"})
                self.assertLess(response.status_code, 500)
                self.assertEqual([], self.sql("SELECT * FROM estimates"))

    def test_job_issue_is_html_escaped(self):
        job = self.run_action("open_job", {"appliance_id": self.assets["refrigerator"], "issue": "<script>alert('test')</script>"})["id"]
        self.login()
        response = self.client.get(f"/jobs/{job}")
        self.assertEqual(200, response.status_code)
        self.assertNotIn(b"<script>alert", response.data)
        self.assertIn(b"&lt;script&gt;", response.data)

    def test_csv_is_restricted_and_neutralizes_formula_text(self):
        self.run_action("open_job", {"appliance_id": self.assets["refrigerator"], "issue": '=HYPERLINK("https://example.invalid","test")'})
        self.login("dispatcher")
        response = self.client.get("/export/jobs.csv")
        self.assertEqual(200, response.status_code)
        rows = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(1, len(rows))
        values = list(rows[0].values())
        self.assertTrue(any("HYPERLINK" in str(value) for value in values))
        self.assertFalse(any(str(value).startswith("=HYPERLINK") for value in values))
        self.client = self.app.test_client()
        self.login("parts")
        self.assertEqual(403, self.client.get("/export/jobs.csv").status_code)

    def test_mutation_get_unknown_action_and_bad_host_are_rejected(self):
        self.login()
        self.assertEqual(405, self.client.get("/action/receive_stock").status_code)
        response = self.post_action("not_an_action", {}, follow=False)
        self.assertLess(response.status_code, 500)
        self.assertEqual(400, self.client.get("/", headers={"Host": "untrusted.example"}).status_code)

    def test_repeated_failed_logins_are_throttled(self):
        self.client.get("/login")
        for _ in range(10):
            response = self.client.post("/login", data={"username": "manager", "password": "wrong", "csrf_token": self.csrf()})
            self.assertEqual(401, response.status_code)
        response = self.client.post("/login", data={"username": "manager", "password": "wrong", "csrf_token": self.csrf()})
        self.assertEqual(429, response.status_code)

    def test_catalogue_search_category_and_pagination_select_expected_models(self):
        for i in range(30):
            self.sql("INSERT INTO models VALUES (?,?,?,?,?,?,?,?)", (
                f"test-page:{i}", "washer", "TEST PAGINATION", f"PAGE-{i:02d}", "100",
                "test-page", str(i), "https://example.invalid/test-only",
            ))
        self.login("dispatcher")
        response = self.client.get("/view/catalog?q=PAGE-&category=washer&page=2")
        text = response.get_data(as_text=True)
        self.assertEqual(200, response.status_code)
        self.assertIn("30 matching records", text)
        self.assertIn("Page 2 of 2", text)
        self.assertIn("PAGE-25", text)
        self.assertNotIn("PAGE-00", text)
        response = self.client.get("/view/catalog?q=PAGE-&category=refrigerator")
        self.assertIn(b"No catalogue records match", response.data)
        response = self.client.get("/view/catalog?q=TEST-3&page=nonsense")
        self.assertIn(b"TEST-3", response.data)
        self.assertIn(b"Page 1 of 1", response.data)
        self.assertNotIn(b"TEST-1</span>", response.data)
        for invalid_page in ("9999999", "-1", "1.5", "²", "9" * 5000):
            with self.subTest(page=invalid_page[:20]):
                response = self.client.get("/view/catalog", query_string={"page": invalid_page})
                self.assertEqual(200, response.status_code)
                self.assertIn(b"Page 1 of 2", response.data)

    def test_catalogue_selection_registers_asset_and_duplicate_serial_is_rejected(self):
        self.login("dispatcher")
        self.post_action("create_customer", {"name": "Demo Web Customer"})
        customer = self.sql("SELECT id FROM customers WHERE name='Demo Web Customer'")[0]["id"]
        response = self.client.get("/view/assets?model_id=fixture:2")
        self.assertEqual(200, response.status_code)
        self.assertIn(b'name="model_id" value="fixture:2"', response.data)
        payload = {"customer_id": customer, "model_id": "fixture:2", "serial": "DEMO-WEB-004"}
        self.post_action("create_asset", payload)
        assets = self.sql("SELECT * FROM appliances WHERE serial='DEMO-WEB-004'")
        self.assertEqual(1, len(assets))
        self.assertEqual(customer, assets[0]["customer_id"])
        self.assertEqual("fixture:2", assets[0]["model_id"])
        self.post_action("create_asset", payload)
        self.assertEqual(1, len(self.sql("SELECT * FROM appliances WHERE serial='DEMO-WEB-004'")))
        self.post_action("open_job", {"appliance_id": assets[0]["id"], "issue": "DEMO registered-asset service"})
        job = self.sql("SELECT id FROM jobs WHERE appliance_id=?", (assets[0]["id"],))[0]["id"]
        response = self.client.get(f"/jobs/{job}")
        self.assertIn(b"Demo Web Customer", response.data)
        self.assertIn(b"TEST-2", response.data)

    def test_recent_requests_and_activity_are_newest_first(self):
        first = self.run_action("open_job", {"appliance_id": self.assets["refrigerator"], "issue": "DEMO-FIRST-REQUEST"})["id"]
        second = self.run_action("open_job", {"appliance_id": self.assets["washer"], "issue": "DEMO-SECOND-REQUEST"})["id"]
        self.login()
        response = self.client.get("/view/dashboard")
        text = response.get_data(as_text=True)
        self.assertLess(text.index("DEMO-SECOND-REQUEST"), text.index("DEMO-FIRST-REQUEST"))
        response = self.client.get("/view/reports")
        text = response.get_data(as_text=True)
        audit_ids = [r["id"] for r in self.sql("SELECT id FROM audit ORDER BY id DESC")]
        self.assertLess(text.index(f"<td>#{audit_ids[0]}</td>"), text.index(f"<td>#{audit_ids[-1]}</td>"))


if __name__ == "__main__":
    unittest.main()
