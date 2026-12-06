# Validation results

The real-data pipeline, business workflow, and HTTP interface were checked separately. The measured service activity below is a deterministic demonstration, not a record of an appliance repair business.

| Check | Observed result | Evidence |
|---|---|---|
| Source-to-catalogue verification | 6,186 frozen source records checked; 5,990 included model records | [Source receipts](data/source_receipts.json), [provenance](data/provenance.json) |
| Offline catalogue rebuild | Byte-identical to committed `models.csv` | `python prepare_data.py --rebuild --output rebuilt_data` |
| Core behavior tests | 23 passed | [Test report](results/test_report.json), [core tests](tests/test_core.py) |
| Flask HTTP workflow tests | 17 passed | [Test report](results/test_report.json), [HTTP tests](tests/test_web.py) |
| Full real-catalogue demonstration | 31 checks passed; zero failed | [Demo report](results/demo_report.json) |
| Invalid demonstration actions | 9 rejected without changes to business or audit records | [Demo report](results/demo_report.json) |
| Executed notebook | All 7 code cells completed without an error output | [Walkthrough](notebooks/Service_Operations_Walkthrough.ipynb) |

The saved test report includes runtime versions, test identities, and hashes of the implementation, templates, stylesheet, and test files. `verify.py` checks those source hashes, the published file manifest, frozen data transformations, demonstration check counts, and notebook execution markers. This verification reads saved evidence; it does not substitute for rerunning the tests.

## Measured demonstration

`demo.py` creates a fresh temporary database, imports all 5,990 real catalogue records, and carries out five authored service scenarios dated December 7, 2026. It leaves the interactive application's database untouched.

| Outcome | Recorded value |
|---|---:|
| Service jobs | 5 |
| Final job statuses | 2 invoiced; 1 cancelled; 1 approved; 1 new |
| Estimate versions | 5 |
| Invoices | 2 |
| Mock payments | $125.00 |
| Unpaid invoice amount | $60.00 |
| Stock movements | 5 |
| Audit events | 30 |
| Reconciliation errors | 0 |

| Demonstration part | Opening on-hand | Receipts | Consumed | Ending on-hand | Held | Available |
|---|---:|---:|---:|---:|---:|---:|
| DEMO-REF | 15 | 0 | 2 | 13 | 0 | 13 |
| DEMO-DISH | 15 | 0 | 0 | 15 | 0 | 15 |
| DEMO-WASH | 15 | 5 | 0 | 20 | 16 | 4 |

The refrigerator repair uses two $20.00 demonstration parts and $85.00 labor, producing the approved $125.00 invoice. A cancelled dishwasher job releases its hold without consuming stock. A labor-only job produces the unpaid $60.00 invoice. A washer job requests 16 units against an initial 15: reservation first fails atomically, then succeeds after five demonstration units are received. One request remains new.

## What the tests exercise

- **Scheduling:** conflicting appointments for either technician or appliance, adjacent visits, skills, business hours, rescheduling rollback, and assignment changes.
- **Approval and billing:** superseded estimates, immutable approved quotes, price snapshots, labor-only completion, invoice uniqueness, mock payment retries, and prohibited transitions.
- **Inventory:** insufficient stock, all-or-nothing multiline reservations, concurrent competing reservations, consumption, cancellation release, and deliberately corrupted balances detected by reconciliation.
- **Permissions and retries:** action roles, technician record scope, inactive accounts, current role/assignment checks before replay, changed payloads using the same request key, and persistent audit/ledger records.
- **HTTP interface:** staff views, complete form workflow, real-catalogue search and pagination, catalogue-to-asset registration, duplicate serial rejection, CSRF, login/session behavior, host validation, escaped text, CSV access/formula protection, and newest-first activity lists.

Core/HTTP tests use small explicitly authored fixture catalogues to isolate workflow rules. The separate demo and notebook exercise the complete real catalogue. Neither set invents historical customer or repair observations.

The notebook was executed sequentially with in-process IPython from both the repository root and the notebook directory. Its execution metadata records that method. A live browser, a socket-based Jupyter kernel/server, mobile rendering, accessibility audit, performance load test, and production deployment were **not** part of this validation.

## Reproduce

From the repository root, using the Python environment described in the [README](README.md):

```bash
python prepare_data.py
python -m unittest discover -s tests -v
python demo.py --output results/demo_report.json
python verify.py
```

The demonstrated controls are useful for explaining software behavior and trade-offs. They do not establish operational ROI, real customer consent, physical inventory accuracy, appliance reliability, or payment settlement.
