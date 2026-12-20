-- Companhia (fase 1): a família pede uma visita curta de companhia (conversa, consulta, mercado, passeio,
-- celular, ajuda leve em casa) e uma cuidadora do cadastro que topou fazer companhia atende.
-- A visita é um plantão comum (mesma convocação, check-in, fatura e repasse) com um motivo (purpose).
-- Sem banho, troca ou remédio: isso continua sendo plantão de cuidado.

ALTER TABLE caregivers ADD COLUMN does_companion BOOLEAN NOT NULL DEFAULT false;

-- Valor por hora de companhia cobrado da família. Vazio = valor padrão da plataforma (homecare/companion.py).
ALTER TABLE patients ADD COLUMN billing_companion_cents INTEGER CHECK (billing_companion_cents >= 0);

ALTER TABLE shifts
    ADD COLUMN purpose      TEXT CHECK (purpose IN ('conversa', 'consulta', 'mercado', 'passeio', 'celular', 'casa')),
    ADD COLUMN family_note  TEXT CHECK (family_note IS NULL OR length(family_note) <= 300),
    ADD COLUMN requested_by BIGINT REFERENCES users(id),
    ADD COLUMN rating       SMALLINT CHECK (rating BETWEEN 1 AND 5),
    ADD COLUMN rating_note  TEXT CHECK (rating_note IS NULL OR length(rating_note) <= 300),
    ADD COLUMN rated_at     TIMESTAMPTZ;
CREATE INDEX shifts_companion_idx ON shifts (patient_id, starts_at) WHERE purpose IS NOT NULL;
