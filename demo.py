"""Run an offline, isolated service-operations demonstration against the real catalogue.

All service activity below is synthetic. The script never opens the application's
database: it creates a temporary SQLite database and removes it on exit.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from core import DomainError, ServiceDesk, initialize


ROOT = Path(__file__).resolve().parent


def run_demo(models_csv: Path | str | None = None) -> dict:
    """Return measured assertions and final state from a fresh demonstration database."""
    catalogue_path = Path(models_csv) if models_csv else ROOT / "data" / "models.csv"
    catalogue_bytes = catalogue_path.read_bytes()
    with catalogue_path.open(encoding="utf-8", newline="") as stream:
        models = list(csv.DictReader(stream))
    checks: list[dict] = []
    blocked: list[dict] = []
    checkpoints: list[dict] = []
    sequence = 0

    def check(name: str, condition: bool, observed=None) -> None:
        if not condition:
            raise AssertionError(f"Demonstration failed: {name}; observed={observed!r}")
        item = {"name": name, "passed": True}
        if observed is not None:
            item["observed"] = observed
        checks.append(item)

    with TemporaryDirectory(prefix="appliance-service-demo-") as temporary:
        database_path = Path(temporary) / "service.sqlite"
        initialize(database_path, catalogue_path)
        desk = ServiceDesk(database_path)

        def command(actor: int, action: str, payload: dict, key: str | None = None) -> dict:
            nonlocal sequence
            sequence += 1
            return desk.execute(actor, action, payload, key or f"demo-{sequence:03d}-{action}")

        def row(table: str, record_id: int) -> dict:
            return next(item for item in desk.snapshot(1)[table] if item["id"] == record_id)

        def reject(name: str, actor: int, action: str, payload: dict) -> None:
            before = desk.snapshot(1)
            try:
                command(actor, action, payload)
            except DomainError as error:
                after = desk.snapshot(1)
                # Rejected attempts must not create business rows or audit mutations.
                unchanged = all(before[table] == after[table] for table in (
                    "jobs", "appointments", "estimates", "estimate_lines", "parts",
                    "reservations", "invoices", "movements", "audit",
                ))
                check(name, unchanged)
                blocked.append({"scenario": name, "message": str(error)})
            else:
                raise AssertionError(f"Expected business rule to reject: {name}")

        def checkpoint(name: str, job_id: int) -> None:
            job = row("jobs", job_id)
            checkpoints.append({
                "step": name,
                "job_id": job_id,
                "status": job["status"],
                "parts": [{key: part[key] for key in (
                    "id", "code", "on_hand", "reserved", "available"
                )} for part in desk.snapshot(1)["parts"]],
            })

        initial = desk.snapshot(1)
        check("Real catalogue imported without losing rows", len(initial["models"]) == len(models), len(models))
        check("All three service categories are represented", set(Counter(m["category"] for m in models)) == {
            "refrigerator", "dishwasher", "washer"
        })

        # Intake uses a real reference model attached to a fictitious owned asset.
        first = command(2, "open_job", {
            "appliance_id": 1, "issue": "Synthetic demonstration: inspect appliance and quote service."
        })["id"]
        command(2, "schedule", {
            "job_id": first, "technician_id": 4,
            "start_at": "2026-12-07T09:00", "end_at": "2026-12-07T11:00",
        })
        checkpoint("Scheduled an eligible technician", first)
        second = command(2, "open_job", {
            "appliance_id": 1, "issue": "Synthetic demonstration: a separate follow-up request."
        })["id"]
        reject("Overlapping appointment rejected without side effects", 2, "schedule", {
            "job_id": second, "technician_id": 4,
            "start_at": "2026-12-07T10:00", "end_at": "2026-12-07T11:00",
        })
        reject("Technician skill mismatch rejected without side effects", 2, "schedule", {
            "job_id": second, "technician_id": 5,
            "start_at": "2026-12-07T11:00", "end_at": "2026-12-07T12:00",
        })
        command(2, "schedule", {
            "job_id": second, "technician_id": 4,
            "start_at": "2026-12-07T11:00", "end_at": "2026-12-07T12:00",
        })
        check("Adjacent appointment accepted", row("jobs", second)["status"] == "scheduled")

        estimate = command(4, "estimate", {
            "job_id": first, "labor_cents": 8500,
            "parts": [{"part_id": 1, "quantity": 2}],
            "diagnosis": "Synthetic training scenario; not an observed defect in this model.",
        })["id"]
        check("Estimate equals labor plus snapshotted part prices", row("estimates", estimate)["total_cents"] == 12500, 12500)
        command(2, "approve", {
            "job_id": first, "estimate_id": estimate,
            "approval_note": "DEMO: simulated customer acceptance recorded by dispatcher.",
        })
        reject("Approved estimate cannot be edited", 4, "estimate", {
            "job_id": first, "labor_cents": 1, "parts": [], "diagnosis": "Attempted revision."
        })
        reject("Repair cannot consume parts before reservation", 4, "complete", {
            "job_id": first, "notes": "Attempted early completion."
        })
        command(3, "reserve_parts", {"job_id": first})
        part = row("parts", 1)
        check("Reservation holds stock without consuming it", (
            part["on_hand"], part["reserved"], part["available"]
        ) == (15, 2, 13), {k: part[k] for k in ("on_hand", "reserved", "available")})
        checkpoint("Reserved the approved quantities", first)
        command(4, "complete", {"job_id": first, "notes": "DEMO: simulated work and quality check completed."})
        check("Completion consumes reserved stock once", row("parts", 1)["on_hand"] == 13, row("parts", 1)["on_hand"])
        invoice = command(2, "invoice", {"job_id": first})["id"]
        check("Invoice preserves the approved estimate total", row("invoices", invoice)["total_cents"] == 12500, row("invoices", invoice)["total_cents"])
        payment_payload = {"invoice_id": invoice, "reference": "MOCK-PAYMENT-001"}
        payment = command(2, "pay_invoice", payment_payload, "demo-payment-retry")
        audit_count = len(desk.snapshot(1)["audit"])
        repeated_payment = command(2, "pay_invoice", payment_payload, "demo-payment-retry")
        check("Exact payment retry returns the original result", repeated_payment == payment)
        check("Payment retry creates no duplicate audit event", len(desk.snapshot(1)["audit"]) == audit_count)
        check("Mock payment marks invoice paid", row("invoices", invoice)["status"] == "paid")
        reject("Invoiced work cannot be cancelled", 2, "cancel", {"job_id": first, "reason": "Attempted late cancellation."})
        checkpoint("Invoiced and recorded a mock payment", first)

        # Estimates retain their version history; only the current proposal can be approved.
        old_estimate = command(4, "estimate", {
            "job_id": second, "labor_cents": 3000,
            "parts": [{"part_id": 1, "quantity": 1}], "diagnosis": "DEMO: initial proposal.",
        })["id"]
        new_estimate = command(4, "estimate", {
            "job_id": second, "labor_cents": 4000,
            "parts": [{"part_id": 1, "quantity": 1}], "diagnosis": "DEMO: revised proposal before acceptance.",
        })["id"]
        check("Prior estimate retained as superseded", row("estimates", old_estimate)["status"] == "superseded")
        check("Revised estimate receives the next version", row("estimates", new_estimate)["version"] == 2)
        reject("Stale estimate approval rejected", 2, "approve", {
            "job_id": second, "estimate_id": old_estimate, "approval_note": "DEMO: stale acceptance."
        })
        command(2, "approve", {
            "job_id": second, "estimate_id": new_estimate, "approval_note": "DEMO: current proposal accepted."
        })
        command(3, "reserve_parts", {"job_id": second})
        check("Second job temporarily reduces available stock", row("parts", 1)["available"] == 12)
        command(2, "cancel", {"job_id": second, "reason": "DEMO: customer cancelled before repair."})
        check("Cancellation releases the hold without changing on-hand stock", (
            row("parts", 1)["on_hand"], row("parts", 1)["reserved"], row("parts", 1)["available"]
        ) == (13, 0, 13))
        checkpoint("Cancelled a job and released its reservation", second)

        # Labor-only work needs acceptance but no fictitious stock movement.
        third = command(2, "open_job", {
            "appliance_id": 2, "issue": "Synthetic demonstration: labor-only service."
        })["id"]
        command(2, "schedule", {
            "job_id": third, "technician_id": 5,
            "start_at": "2026-12-07T09:00", "end_at": "2026-12-07T10:00",
        })
        labor_estimate = command(5, "estimate", {
            "job_id": third, "labor_cents": 6000, "parts": [], "diagnosis": "DEMO: no replacement parts required."
        })["id"]
        command(2, "approve", {
            "job_id": third, "estimate_id": labor_estimate, "approval_note": "DEMO: labor-only service accepted."
        })
        movement_count = len(desk.snapshot(1)["movements"])
        command(5, "complete", {"job_id": third, "notes": "DEMO: labor-only service completed."})
        check("Labor-only completion creates no stock movements", len(desk.snapshot(1)["movements"]) == movement_count)
        second_invoice = command(2, "invoice", {"job_id": third})["id"]
        check("Unpaid invoice remains issued", row("invoices", second_invoice)["status"] == "issued")

        # A deliberately large simulated request illustrates shortage and replenishment.
        fourth = command(2, "open_job", {
            "appliance_id": 3, "issue": "Synthetic stress scenario: large parts quantity to exercise shortage handling."
        })["id"]
        command(2, "schedule", {
            "job_id": fourth, "technician_id": 5,
            "start_at": "2026-12-07T10:00", "end_at": "2026-12-07T11:00",
        })
        shortage_estimate = command(5, "estimate", {
            "job_id": fourth, "labor_cents": 2000,
            "parts": [{"part_id": 3, "quantity": 16}], "diagnosis": "DEMO stress test, not a realistic repair bill.",
        })["id"]
        command(2, "approve", {
            "job_id": fourth, "estimate_id": shortage_estimate, "approval_note": "DEMO: stress-test proposal accepted."
        })
        reject("Insufficient available stock blocks reservation atomically", 3, "reserve_parts", {"job_id": fourth})
        receipt_payload = {"part_id": 3, "quantity": 5, "reference": "DEMO-RECEIPT-001"}
        receipt = command(3, "receive_stock", receipt_payload, "demo-stock-retry")
        repeated_receipt = command(3, "receive_stock", receipt_payload, "demo-stock-retry")
        check("Stock-receipt retry is idempotent", receipt == repeated_receipt and row("parts", 3)["on_hand"] == 20)
        command(3, "reserve_parts", {"job_id": fourth})
        check("Replenishment makes the requested reservation possible", (
            row("parts", 3)["on_hand"], row("parts", 3)["reserved"], row("parts", 3)["available"]
        ) == (20, 16, 4))
        reject("Inventory role cannot invoice jobs", 3, "invoice", {"job_id": fourth})
        reject("Unassigned technician cannot complete another technician's job", 4, "complete", {
            "job_id": fourth, "notes": "Attempted action outside assignment."
        })
        checkpoint("Reserved stock after replenishment; repair still pending", fourth)

        # Demonstrate the normalized customer -> owned asset -> job relationship.
        customer = command(2, "create_customer", {"name": "Demo Customer 4"})["id"]
        real_model = next(model for model in models if model["category"] == "refrigerator")
        asset = command(2, "create_asset", {
            "customer_id": customer, "model_id": real_model["model_id"], "serial": "DEMO-ASSET-004"
        })["id"]
        fifth = command(2, "open_job", {"appliance_id": asset, "issue": "Synthetic request awaiting scheduling."})["id"]
        check("New owned asset references a real catalogue model", row("appliances", asset)["model_id"] == real_model["model_id"])
        check("New intake remains unassigned until scheduling", row("jobs", fifth)["status"] == "new")
        technician_jobs = {job["id"] for job in desk.snapshot(4)["jobs"]}
        check("Technician view excludes other technicians' and unassigned jobs", technician_jobs == {first, second}, sorted(technician_jobs))

        reconciliation = desk.reconcile(1)
        check("Final stock, reservation, and invoice reconciliation passes", reconciliation["ok"], reconciliation)
        final = desk.snapshot(1)
        paid_cents = sum(invoice["total_cents"] for invoice in final["invoices"] if invoice["status"] == "paid")
        issued_cents = sum(invoice["total_cents"] for invoice in final["invoices"] if invoice["status"] == "issued")
        report = {
            "report_version": 1,
            "scenario_type": "synthetic service activity linked to real EPA product references",
            "real_world_data": {
                "source": "U.S. EPA ENERGY STAR product datasets",
                "file": "data/models.csv",
                "sha256": hashlib.sha256(catalogue_bytes).hexdigest(),
                "model_count": len(models),
                "category_counts": dict(sorted(Counter(model["category"] for model in models).items())),
                "note": "Product reference records are real. No repair observation, reliability claim, price, or customer history is supplied by these datasets.",
            },
            "simulation": {
                "appointment_timezone": "America/New_York",
                "scenario_date": "2026-12-07",
                "currency": "USD",
                "job_count": len(final["jobs"]),
                "job_status_counts": dict(sorted(Counter(job["status"] for job in final["jobs"]).items())),
                "estimate_count": len(final["estimates"]),
                "invoice_count": len(final["invoices"]),
                "mock_paid_cents": paid_cents,
                "unpaid_invoice_cents": issued_cents,
                "stock_movements": len(final["movements"]),
                "audit_events": len(final["audit"]),
                "parts": [{key: part[key] for key in ("id", "code", "on_hand", "reserved", "available")} for part in final["parts"]],
            },
            "verification": {
                "passed": len(checks), "failed": 0, "checks": checks,
                "blocked_scenarios": blocked, "reconciliation": reconciliation,
            },
            "workflow_checkpoints": checkpoints,
            "limitations": [
                "This is a deterministic demonstration, not a measurement of repair success, customer satisfaction, technician productivity, or return on investment.",
                "Customers, owned assets, serial numbers, staff, skills, appointments, parts, prices, approvals, service outcomes, and payments are synthetic.",
                "Parts categories are demonstration routing constraints, not verified manufacturer compatibility.",
                "Mock payment records do not move money or contact a payment provider.",
                "Every run uses a fresh temporary database; the application's operational database is untouched.",
            ],
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional JSON report path.")
    arguments = parser.parse_args()
    report = run_demo()
    if arguments.output:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        arguments.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "real_models": report["real_world_data"]["model_count"],
        "passed_checks": report["verification"]["passed"],
        "blocked_scenarios": len(report["verification"]["blocked_scenarios"]),
        "simulation": report["simulation"],
        "reconciliation": report["verification"]["reconciliation"],
    }, indent=2))


if __name__ == "__main__":
    main()
