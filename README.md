# Appliance Service Operations

**A working repair-service application built around 5,990 real EPA appliance model records.**

Coordinate a service request from appliance intake through technician scheduling, estimate approval, parts reservation, repair completion, and invoicing. The project demonstrates how business rules keep appointment, stock, and billing records consistent when people change plans or retry actions.

Built by **Joe B. Williams** with Python, Flask, and SQLite. It runs locally without a cloud workspace, API key, paid service, or GPU.

## What you can do

- Search actual refrigerator, dishwasher, and washer models from public EPA data, then register a demonstration customer asset.
- Schedule a qualified technician; conflicting technician or appliance appointments are rejected.
- Propose versioned estimates and record acceptance of the current version.
- Reserve every required part together, release holds on cancellation, and consume stock when a repair completes.
- Issue an invoice at the approved amount and record a clearly labeled mock payment.
- Explore role permissions, service history, CSV export, audit records, and stock/invoice reconciliation.

**Real data:** brands, model/model-family strings, EPA identifiers, categories, and annual energy ratings. **Simulated activity:** customers, ownership, serial numbers, technician skills, jobs, parts, stock, prices, approvals, and payments. A demonstration issue attached to a product does not represent an observed defect. See [data and limitations](DATA_AND_LIMITATIONS.md).

## Run the application

Download or clone the **whole repository** and open a terminal in its root folder. Python 3.11+ is required; validation used Python 3.12.

```bash
git clone https://github.com/DrWilliams1/appliance-service-operations.git
cd appliance-service-operations
python -m venv .venv
```

Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

macOS / Linux:

```bash
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

Open **http://127.0.0.1:5000**. The application creates its local database on first start and preserves it across restarts. The public catalogue is already included; starting the application does not download data. Stop the server with Ctrl+C.

All demo accounts use password **`DemoService2026!`**:

| Username | Role | Primary workflow |
|---|---|---|
| `manager` | Manager | Explore the complete demonstration and reconciliation |
| `dispatcher` | Dispatcher | Intake, appointments, acceptance, invoices, mock payments |
| `parts` | Inventory | Reserve parts and receive demonstration stock |
| `tech_cold` | Technician | Refrigerator estimates and completion on assigned jobs |
| `tech_wet` | Technician | Dishwasher/washer estimates and completion on assigned jobs |

Use invented customer information. These public demo credentials and the development server are intended for local evaluation. The app binds to the loopback interface, with debugging disabled. GitHub hosts the source; it does not host the running Flask application.

## A five-minute walkthrough

1. Sign in as `manager`. The initial dashboard has no service jobs, three demonstration assets, and 15 units of each generic demonstration part.
2. Open **Service requests**. Choose asset **#1** and enter `Demonstration inspection request`. Open the request.
3. Schedule the refrigeration technician for a weekday, **09:00–10:00**, using New York local time. Visits must be 30–240 minutes between 08:00 and 18:00.
4. Propose an estimate with labor **$85.00** and **2 DEMO-REF** parts at $20.00 each. The total is **$125.00**.
5. Record a demonstration customer acceptance note, then reserve the approved parts. On-hand remains **15** and available stock becomes **13**.
6. Record repair completion. On-hand becomes **13**, the hold is consumed, and the service notes are retained.
7. Issue the **$125.00** invoice and record a mock payment reference. No money is collected.
8. Open **Reconciliation** to check the supporting records. To try a conflict, create a second request and attempt an overlapping appointment **before completing the first visit**.

To register another model, search **Real appliance catalogue**, select **Register asset**, choose a demonstration customer, and enter a unique demonstration serial. New requests can use that asset.

## Reproduce the evidence

Use your virtual environment's Python executable in place of `python` below, or activate the environment first.

```bash
python prepare_data.py
python -m unittest discover -s tests -v
python demo.py --output results/demo_report.json
python verify.py
```

The demo creates a **temporary database**, so it does not alter your interactive application's records. [RESULTS.md](RESULTS.md) explains the measured scenarios and test scope. Saved evidence lives in [results/](results/).

Open [the executed notebook](notebooks/Service_Operations_Walkthrough.ipynb) directly on GitHub to review the catalogue and workflow outputs. To run it locally, optionally install JupyterLab in the same environment:

```bash
python -m pip install jupyterlab
python -m jupyterlab
```

Keep the notebook inside this repository. It imports this project's `core.py` and `demo.py`; those are local modules, not packages to install from PyPI. The notebook runs from the repository root or its `notebooks` folder. Saved notebook cells were executed with in-process IPython; a browser/Jupyter server was not part of validation.

## Data provenance

| EPA source | Included model records |
|---|---:|
| [Residential refrigerators](https://data.energystar.gov/d/p5st-her9) | 4,815 |
| [Residential dishwashers](https://data.energystar.gov/d/q8py-6w3f) | 754 |
| [Residential clothes washers](https://data.energystar.gov/d/bghd-e2wd) | 421 |
| **Total** | **5,990** |

The December 6, 2026 snapshot retains all 6,186 downloaded source records and their metadata. The importer excludes 196 coolers/standalone freezers from the refrigerator category. Literal model-family wildcards are preserved. Every included row can be checked against the committed source evidence; the offline rebuild produces the same catalogue bytes.

See [data/README.md](data/README.md) for fields, source timestamps, exclusions, hashes, API queries, and the [EPA data terms](https://edg.epa.gov/EPA_Data_License.html). This is a reference snapshot, not a live certification service or a repair-history dataset.

## Design and trade-offs

[DESIGN.md](DESIGN.md) explains the normalized objects, lifecycle, permissions, and transaction rules. The main implementation is deliberately small:

| Component | Responsibility |
|---|---|
| `core.py` + `schema.sql` | Commands, validation, transactions, reservations, immutable financial history |
| `app.py` + `templates/` + `static/` | Local Flask interface, sessions, CSRF checks, role-aware forms |
| `prepare_data.py` + `data/` | Real-source snapshot, deterministic transformation, verification |
| `demo.py` + `notebooks/` | Reproducible business scenarios and an executed walkthrough |
| `tests/` + `results/` | Behavioral/HTTP checks and saved evidence |

SQLite serializes writes. The scheduling rules prevent overlaps but do not optimize travel, breaks, or holidays. Parts are fictitious category-level examples, not verified manufacturer fitment. The workflow has no tax, warranty adjudication, change orders, refunds, or real payment processing. No measured revenue improvement, time saving, or repair success rate is claimed.

Local state is stored in `.local/` and ignored by Git. To start a separate demonstration, stop the app and move the whole `.local` directory to a backup name before restarting. Do not replace the catalogue under an existing database: startup checks its fingerprint and requires a separate database for a different snapshot.

Software: [MIT license](LICENSE). Public source data retain their separately documented terms.
