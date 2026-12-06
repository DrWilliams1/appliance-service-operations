# Appliance Service Operations: design

This application coordinates the work between a service dispatcher, a technician, and a parts desk. A service request becomes a scheduled visit, an approved estimate, a reserved set of parts, a completed repair, and an invoice. Each step retains the records needed to explain the next one.

The business questions are concrete: Can this technician take this appointment? Has the current estimate been approved? Is the required stock still available? Can the repair be completed without taking another job's reserved parts? Does the invoice preserve the amount that was approved?

The public appliance catalogue supplies 5,990 actual model or model-family records. The service workflow is a reproducible demonstration, with invented customers, staff, serial numbers, parts, prices, and repair activity. [Data and limitations](DATA_AND_LIMITATIONS.md) explains that boundary.

## Object model

A customer may own several appliances. A catalogue model describes a product; an appliance identifies one demonstration asset with a serial number. A service job describes one issue for that asset. Technician assignments belong to jobs and appointments, rather than to the customer record.

```mermaid
erDiagram
    direction TB
    CUSTOMER ||--o{ APPLIANCE : owns
    MODEL ||--o{ APPLIANCE : describes
    APPLIANCE ||--o{ JOB : has
    JOB ||--o{ APPOINTMENT : retains
    USER ||--o{ APPOINTMENT : receives
```

Appointments preserve rescheduling history. A job has at most one active appointment. A staff member's role supplies permissions; a technician's category skills determine which appliance appointments the dispatcher can assign. The parts department is represented by the inventory role and its stock workflows, rather than by treating individual employees as separate departments.

| Record | Responsibility | Important relationship |
| --- | --- | --- |
| Model | Source-backed brand, model number, category, and energy-use reference | One public model can describe many demonstration assets |
| Customer and appliance | Ownership and asset identity | An asset can accumulate several service jobs |
| Job and appointment | Issue, assignment, visit time, and progress | Appointment history survives rescheduling |
| Estimate and estimate line | Version, diagnosis, labor amount, quantities, and quoted unit prices | Approval selects the current estimate version |
| Part and reservation | On-hand quantity and stock committed to a job | A reservation reduces availability without reducing on-hand stock |
| Inventory movement | Signed stock change and its reason | Opening stock, receipts, and repair consumption explain balances |
| Invoice | Amount copied from the approved estimate | One invoice per completed job |
| Audit and request record | Who performed an action and whether a request already succeeded | Business writes and their evidence commit together |

An approved estimate is preserved. Changing the current inventory price later cannot change its quoted unit prices or the resulting invoice. The monetary representation is integer USD cents, avoiding binary floating-point rounding during addition and multiplication.

## Job lifecycle

```mermaid
flowchart TD
    N["New"] --> S["Scheduled"]
    S --> A["Awaiting approval"]
    A --> A
    A --> P["Approved"]
    P --> C["Completed"]
    C --> I["Invoiced"]
    N --> X["Cancelled"]
    S --> X
    A --> X
    P --> X
```

The loop at **Awaiting approval** creates a replacement estimate version and marks the earlier proposed version as superseded. It does not overwrite the earlier quote. Approval must refer to the latest proposed estimate. The approval note is a staff-entered demonstration record; there is no customer signature or customer login.

Parts reservation is a separate step while the job is approved. Repair completion requires all quoted parts to be held for that job. Completion consumes those reservations, reduces stock, writes the corresponding movements, records repair notes, and completes the appointment in one transaction. A labor-only job has no parts requirement.

Cancellation is available before completion. It releases held parts and cancels the active appointment while retaining the job and estimate history. An invoice can be issued only after completion. Recording a mock payment changes the invoice from issued to paid; the job remains invoiced. No money moves outside the application.

## Role boundaries

| Action | Manager | Dispatcher | Inventory | Assigned technician |
| --- | --- | --- | --- | --- |
| Create customer, register appliance, open job | Yes | Yes | No | No |
| Schedule or reschedule | Yes | Yes | No | No |
| Propose an estimate | Yes | No | No | Yes |
| Record estimate approval | Yes | Yes | No | No |
| Reserve parts or receive stock | Yes | No | Yes | No |
| Complete a repair | Yes | No | No | Yes |
| Issue invoice or record mock payment | Yes | Yes | No | No |
| Cancel an unfinished job | Yes | Yes | No | No |
| Read audit records or run reconciliation | Yes | No | No | No |

Technicians see the jobs assigned to them and the related customer, appliance, appointment, estimate, reservation, and invoice records. Catalogue, inventory, and public staff information are shared reference data. Other roles can read the service workspace; their write permissions remain restricted by the table. These are application rules enforced by the core, including when it is called without the web interface.

## Scheduling rules

Appointments use **America/New_York local wall-clock time**, entered to whole minutes without a timezone offset. The demonstration working window is Monday through Friday, 08:00–18:00, and an appointment must last 30–240 minutes within one day. Those hours are fixed project assumptions, not observed staff availability. Audit and record-creation timestamps use UTC. Historical appointments are allowed so the demonstration can be replayed.

The technician must have the appliance category skill. An active appointment cannot overlap another active appointment for either the same technician or the same appliance. Intervals are half-open: a visit ending at 10:00 and another beginning at 10:00 do not overlap. A rejected reschedule leaves the existing appointment intact.

This is conflict prevention, not route optimization. The application does not account for travel time, breaks, leave, holidays, emergency priority, or multi-technician repairs.

## Transaction and retry behavior

Each mutation runs inside a SQLite `BEGIN IMMEDIATE` transaction. Foreign keys preserve relationships, and a busy timeout allows a competing writer to finish. Stock availability is checked inside that transaction so two reservations cannot both consume the same available quantity.

For a part:

`available = on_hand − sum(held reservation quantities)`

A reservation either holds every required line or holds none. Receiving stock changes on-hand quantity and adds a positive movement. Completing a repair changes on-hand quantity and adds a negative movement. Cancelling a job releases its holds without a stock movement, because no physical stock was consumed.

Every mutation carries a request key. The stored identity includes the actor and a hash of the action and payload. An exact authorized retry returns the recorded result; reusing the key for different input is rejected. Current role and assignment restrictions are checked before returning a previous result, so a stored request is not a permanent grant of authority.

The business changes, inventory movements, audit record, and successful request result commit together. Validation failures roll back the transaction. Database triggers reject changes to audit records, stock movements, approved estimates, estimate-line history, and invoice amounts. This protects those records through the supported database interface; it is not protection against an administrator replacing the database or its schema.

The manager's reconciliation compares recorded stock with signed movements and checks reservation, consumption, appointment, and estimate/invoice consistency. These checks provide evidence about application records; they do not confirm physical inventory.

## Local web interface

`python app.py` starts Flask's development server on `127.0.0.1:5000` with debug mode off. The application serves its own templates and CSS and executes no browser JavaScript. It includes catalogue search and pagination, appliance registration, service forms, a schedule, stock views, and a manager reconciliation page. Managers and dispatchers can export service requests as CSV.

Login uses hashed passwords and a signed session cookie. The web interface checks CSRF tokens on POST requests, reads the user's current role from the database, restricts accepted host names to local addresses, and applies a content security policy. Login failures are throttled per client address in process memory. This is a local development setup: it does not supply a public web server, TLS, persistent distributed rate limiting, password recovery, or account administration.

## Implementation choices and trade-offs

| Choice | Benefit | Cost or boundary |
| --- | --- | --- |
| Flask with server-rendered pages | A small local application with explicit forms and few runtime dependencies | No offline mobile technician app or live dispatch updates |
| SQLite | Reproducible setup without a hosted database or paid service | One writer at a time; a multi-site deployment would need additional capacity and operational design |
| Explicit lifecycle commands | Invalid transitions are rejected at one business-logic boundary | Adding workflows requires defined transitions and supporting tests |
| Versioned estimates and price snapshots | Approval and billing can be traced to the same quoted values | Post-approval changes require a future change-order workflow |
| Committed public-data snapshot | The demonstration runs without an API key or a network call | Catalogue content is fixed to the documented snapshot until rebuilt |
| Separate holds and stock movements | Available, reserved, and consumed quantities remain distinguishable | A production system would also need purchasing, receipts against orders, and physical stock adjustment workflows |

The service-domain starting point uses the object-modeling concepts discussed in Scott Tilley's *Systems Analysis and Design*, 13th edition (Cengage, 2025). This repository implements its own normalized records, transaction rules, and demonstration workflow; the original case's named customer and employee examples are not included.
