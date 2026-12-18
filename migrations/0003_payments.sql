-- Fase 3: chave Pix do cuidador, pagamentos (repasses) e eventos do Asaas.

ALTER TABLE caregivers
    ADD COLUMN pix_key TEXT,
    ADD COLUMN pix_key_type TEXT CHECK (pix_key_type IN ('CPF', 'CNPJ', 'EMAIL', 'PHONE', 'EVP')),
    ADD CONSTRAINT caregivers_pix_pair CHECK ((pix_key IS NULL) = (pix_key_type IS NULL));

-- Um pagamento por cuidador e período. O valor é o LÍQUIDO da folha (calculado pelo contador),
-- que pode diferir da soma bruta dos itens (descontos de INSS/IRRF etc.).
CREATE TABLE payouts (
    id               BIGSERIAL PRIMARY KEY,
    agency_id        BIGINT NOT NULL REFERENCES agencies(id),
    pay_period_id    BIGINT NOT NULL REFERENCES pay_periods(id),
    caregiver_id     BIGINT NOT NULL REFERENCES caregivers(user_id),
    gross_cents      INTEGER NOT NULL CHECK (gross_cents >= 0),
    net_cents        INTEGER NOT NULL CHECK (net_cents > 0),
    method           TEXT NOT NULL CHECK (method IN ('asaas', 'manual')),
    status           TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'processing', 'unknown', 'done', 'failed', 'cancelled')),
    pix_key          TEXT,
    pix_key_type     TEXT,
    provider_id      TEXT UNIQUE,
    provider_status  TEXT,
    receipt_url      TEXT,
    reference        TEXT,
    error            TEXT,
    created_by       BIGINT REFERENCES users(id),
    sent_by          BIGINT REFERENCES users(id),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at          TIMESTAMPTZ,
    paid_at          TIMESTAMPTZ
);
CREATE UNIQUE INDEX payouts_one_live_per_period ON payouts (pay_period_id, caregiver_id)
    WHERE status NOT IN ('failed', 'cancelled');

ALTER TABLE pay_items ADD COLUMN payout_id BIGINT REFERENCES payouts(id);
ALTER TABLE pay_items ADD COLUMN adjust_reason TEXT;

CREATE TABLE asaas_events (
    id           TEXT PRIMARY KEY,
    event        TEXT NOT NULL,
    payload      JSONB NOT NULL,
    received_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
