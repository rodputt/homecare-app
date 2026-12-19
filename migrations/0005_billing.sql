-- Cobrança das famílias (entrada de dinheiro). O valor cobrado por hora é por idoso; quem paga é um
-- contato marcado como pagador (precisa de CPF ou CNPJ para o Asaas emitir a cobrança).
ALTER TABLE patients
    ADD COLUMN billing_hourly_cents INTEGER CHECK (billing_hourly_cents >= 0);

ALTER TABLE patient_contacts
    ADD COLUMN cpf_cnpj          TEXT,
    ADD COLUMN email             TEXT,
    ADD COLUMN is_payer          BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN asaas_customer_id TEXT;
CREATE UNIQUE INDEX patient_contacts_one_payer ON patient_contacts (patient_id) WHERE is_payer;

-- Fatura: as horas realizadas de um idoso num período, vezes o valor por hora.
CREATE TABLE invoices (
    id               BIGSERIAL PRIMARY KEY,
    agency_id        BIGINT NOT NULL REFERENCES agencies(id),
    patient_id       BIGINT NOT NULL REFERENCES patients(id),
    payer_contact_id BIGINT REFERENCES patient_contacts(id),
    starts_on        DATE NOT NULL,
    ends_on          DATE NOT NULL CHECK (ends_on >= starts_on),
    minutes          INTEGER NOT NULL CHECK (minutes >= 0),
    hourly_cents     INTEGER NOT NULL CHECK (hourly_cents >= 0),
    amount_cents     INTEGER NOT NULL CHECK (amount_cents > 0),
    due_date         DATE NOT NULL,
    status           TEXT NOT NULL DEFAULT 'draft'
                     CHECK (status IN ('draft', 'pending', 'overdue', 'paid', 'refunded', 'cancelled', 'unknown')),
    method           TEXT CHECK (method IN ('asaas', 'manual')),
    provider_id      TEXT UNIQUE,
    provider_status  TEXT,
    invoice_url      TEXT,
    pix_payload      TEXT,
    billing_type     TEXT,
    net_cents        INTEGER,
    reference        TEXT,
    error            TEXT,
    created_by       BIGINT REFERENCES users(id),
    issued_by        BIGINT REFERENCES users(id),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    issued_at        TIMESTAMPTZ,
    paid_at          TIMESTAMPTZ
);
CREATE UNIQUE INDEX invoices_one_live_per_period ON invoices (patient_id, starts_on, ends_on)
    WHERE status NOT IN ('cancelled');
CREATE INDEX invoices_agency_status ON invoices (agency_id, status);

-- Cada plantão entra em uma fatura só.
CREATE TABLE invoice_items (
    id           BIGSERIAL PRIMARY KEY,
    invoice_id   BIGINT NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    shift_id     BIGINT NOT NULL REFERENCES shifts(id),
    minutes      INTEGER NOT NULL CHECK (minutes >= 0),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    active       BOOLEAN NOT NULL DEFAULT true
);
CREATE UNIQUE INDEX invoice_items_shift_once ON invoice_items (shift_id) WHERE active;
