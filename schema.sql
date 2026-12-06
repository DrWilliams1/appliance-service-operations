PRAGMA application_id = 1095978831;
PRAGMA user_version = 1;

CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE users (
 id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE,
 display_name TEXT NOT NULL, role TEXT NOT NULL
 CHECK(role IN ('manager','dispatcher','inventory','technician')),
 password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
);
CREATE TABLE skills (
 user_id INTEGER NOT NULL REFERENCES users(id), category TEXT NOT NULL,
 PRIMARY KEY(user_id,category)
);
CREATE TABLE models (
 model_id TEXT PRIMARY KEY, category TEXT NOT NULL
 CHECK(category IN ('refrigerator','dishwasher','washer')),
 brand TEXT NOT NULL, model_number TEXT NOT NULL, annual_kwh TEXT NOT NULL,
 source_dataset TEXT NOT NULL, source_id TEXT NOT NULL, source_url TEXT NOT NULL
);
CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE appliances (
 id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
 model_id TEXT NOT NULL REFERENCES models(model_id), serial TEXT NOT NULL,
 UNIQUE(model_id,serial)
);
CREATE TABLE jobs (
 id INTEGER PRIMARY KEY, appliance_id INTEGER NOT NULL REFERENCES appliances(id),
 issue TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new'
 CHECK(status IN ('new','scheduled','awaiting_approval','approved','completed','invoiced','cancelled')),
 technician_id INTEGER REFERENCES users(id), created_at TEXT NOT NULL,
 notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE appointments (
 id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
 technician_id INTEGER NOT NULL REFERENCES users(id), start_at TEXT NOT NULL,
 end_at TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('active','cancelled','completed')),
 CHECK(start_at < end_at)
);
CREATE UNIQUE INDEX one_active_appointment ON appointments(job_id) WHERE status='active';
CREATE INDEX appointments_overlap ON appointments(technician_id,start_at,end_at) WHERE status='active';
CREATE TABLE estimates (
 id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
 version INTEGER NOT NULL CHECK(version>0), labor_cents INTEGER NOT NULL CHECK(labor_cents>=0),
 total_cents INTEGER NOT NULL CHECK(total_cents>=0), diagnosis TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('proposed','superseded','approved')),
 approval_note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
 approved_at TEXT, approved_by INTEGER REFERENCES users(id),
 UNIQUE(job_id,version)
);
CREATE UNIQUE INDEX one_proposed_estimate ON estimates(job_id) WHERE status='proposed';
CREATE UNIQUE INDEX one_approved_estimate ON estimates(job_id) WHERE status='approved';
CREATE TABLE parts (
 id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
 category TEXT NOT NULL CHECK(category IN ('refrigerator','dishwasher','washer')),
 on_hand INTEGER NOT NULL CHECK(on_hand>=0), unit_cents INTEGER NOT NULL CHECK(unit_cents>=0)
);
CREATE TABLE estimate_lines (
 id INTEGER PRIMARY KEY, estimate_id INTEGER NOT NULL REFERENCES estimates(id),
 part_id INTEGER NOT NULL REFERENCES parts(id), quantity INTEGER NOT NULL CHECK(quantity>0),
 unit_cents INTEGER NOT NULL CHECK(unit_cents>=0), UNIQUE(estimate_id,part_id)
);
CREATE TABLE reservations (
 id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
 part_id INTEGER NOT NULL REFERENCES parts(id), quantity INTEGER NOT NULL CHECK(quantity>0),
 status TEXT NOT NULL CHECK(status IN ('held','consumed','released')),
 UNIQUE(job_id,part_id)
);
CREATE TABLE invoices (
 id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL UNIQUE REFERENCES jobs(id),
 estimate_id INTEGER NOT NULL UNIQUE REFERENCES estimates(id),
 total_cents INTEGER NOT NULL CHECK(total_cents>=0),
 status TEXT NOT NULL CHECK(status IN ('issued','paid')),
 created_at TEXT NOT NULL, payment_reference TEXT NOT NULL DEFAULT '', paid_at TEXT
);
CREATE TABLE movements (
 id INTEGER PRIMARY KEY, part_id INTEGER NOT NULL REFERENCES parts(id),
 quantity INTEGER NOT NULL CHECK(quantity<>0),
 kind TEXT NOT NULL CHECK(kind IN ('opening','receipt','consumption')),
 job_id INTEGER REFERENCES jobs(id), reference TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
 CHECK((kind='consumption' AND quantity<0 AND job_id IS NOT NULL) OR
       (kind IN ('opening','receipt') AND quantity>0 AND job_id IS NULL))
);
CREATE UNIQUE INDEX one_consumption_per_job_part ON movements(job_id,part_id) WHERE kind='consumption';
CREATE TABLE audit (
 id INTEGER PRIMARY KEY, actor_id INTEGER NOT NULL REFERENCES users(id),
 action TEXT NOT NULL, entity_id INTEGER, created_at TEXT NOT NULL, details TEXT NOT NULL
);
CREATE TABLE requests (
 actor_id INTEGER NOT NULL REFERENCES users(id), request_key TEXT NOT NULL,
 payload_hash TEXT NOT NULL, result_json TEXT NOT NULL, PRIMARY KEY(actor_id,request_key)
);

CREATE TRIGGER immutable_audit_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT,'Audit records are immutable'); END;
CREATE TRIGGER immutable_audit_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT,'Audit records are immutable'); END;
CREATE TRIGGER immutable_movement_update BEFORE UPDATE ON movements BEGIN SELECT RAISE(ABORT,'Stock movements are immutable'); END;
CREATE TRIGGER immutable_movement_delete BEFORE DELETE ON movements BEGIN SELECT RAISE(ABORT,'Stock movements are immutable'); END;
CREATE TRIGGER immutable_approved_estimate BEFORE UPDATE ON estimates WHEN OLD.status='approved'
 BEGIN SELECT RAISE(ABORT,'Approved estimates are immutable'); END;
CREATE TRIGGER immutable_estimate_delete BEFORE DELETE ON estimates
 BEGIN SELECT RAISE(ABORT,'Estimate history cannot be deleted'); END;
CREATE TRIGGER immutable_estimate_line_update BEFORE UPDATE ON estimate_lines
 BEGIN SELECT RAISE(ABORT,'Estimate line history is immutable'); END;
CREATE TRIGGER immutable_estimate_line_delete BEFORE DELETE ON estimate_lines
 BEGIN SELECT RAISE(ABORT,'Estimate line history is immutable'); END;
CREATE TRIGGER no_add_approved_estimate_line BEFORE INSERT ON estimate_lines
 WHEN (SELECT status FROM estimates WHERE id=NEW.estimate_id)!='proposed'
 BEGIN SELECT RAISE(ABORT,'Only proposed estimates accept lines'); END;
CREATE TRIGGER immutable_invoice_value BEFORE UPDATE OF job_id,estimate_id,total_cents,created_at ON invoices
 BEGIN SELECT RAISE(ABORT,'Invoice amounts and origins are immutable'); END;
CREATE TRIGGER immutable_invoice_delete BEFORE DELETE ON invoices
 BEGIN SELECT RAISE(ABORT,'Invoices cannot be deleted'); END;
