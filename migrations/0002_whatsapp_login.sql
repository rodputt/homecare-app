-- Fase 2: login por código, convites, WhatsApp (entrada e saída duráveis) e estado da conversa.

ALTER TABLE users ADD COLUMN wa_last_inbound_at TIMESTAMPTZ;

-- Códigos de 6 dígitos para login e ativação. Só o hash fica no banco.
CREATE TABLE auth_codes (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT NOT NULL REFERENCES users(id),
    channel      TEXT NOT NULL CHECK (channel IN ('whatsapp', 'email')),
    destination  TEXT NOT NULL,
    purpose      TEXT NOT NULL CHECK (purpose IN ('login', 'invite')),
    code_hash    TEXT NOT NULL,
    attempts     SMALLINT NOT NULL DEFAULT 0,
    expires_at   TIMESTAMPTZ NOT NULL,
    consumed_at  TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    ip           TEXT
);
CREATE INDEX auth_codes_dest_idx ON auth_codes (destination, created_at DESC);

-- Convite enviado pelo admin. O token do link também só existe como hash.
CREATE TABLE invites (
    id           BIGSERIAL PRIMARY KEY,
    agency_id    BIGINT NOT NULL REFERENCES agencies(id),
    user_id      BIGINT NOT NULL REFERENCES users(id),
    token_hash   TEXT NOT NULL UNIQUE,
    expires_at   TIMESTAMPTZ NOT NULL,
    accepted_at  TIMESTAMPTZ,
    created_by   BIGINT REFERENCES users(id),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Mensagens recebidas da Meta: gravadas no webhook, processadas pelo worker (nunca no request).
CREATE TABLE wa_inbox (
    id            BIGSERIAL PRIMARY KEY,
    meta_id       TEXT NOT NULL UNIQUE,
    phone         TEXT NOT NULL,
    message       JSONB NOT NULL,
    received_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    status        TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'review')),
    attempts      SMALLINT NOT NULL DEFAULT 0,
    processed_at  TIMESTAMPTZ
);
CREATE INDEX wa_inbox_pending_idx ON wa_inbox (id) WHERE status = 'pending';

-- Mensagens a enviar. dedupe_key impede lembrete ou convocação duplicada.
CREATE TABLE wa_outbox (
    id            BIGSERIAL PRIMARY KEY,
    agency_id     BIGINT REFERENCES agencies(id),
    user_id       BIGINT REFERENCES users(id),
    phone         TEXT NOT NULL,
    kind          TEXT NOT NULL,
    params        JSONB NOT NULL DEFAULT '{}'::jsonb,
    dedupe_key    TEXT UNIQUE,
    shift_id      BIGINT REFERENCES shifts(id),
    offer_id      BIGINT REFERENCES shift_offers(id),
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'sent', 'simulated', 'failed', 'skipped')),
    attempts      SMALLINT NOT NULL DEFAULT 0,
    last_error    TEXT,
    meta_id       TEXT,
    delivery      TEXT,
    not_before    TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at       TIMESTAMPTZ
);
CREATE INDEX wa_outbox_pending_idx ON wa_outbox (not_before) WHERE status = 'pending';
CREATE INDEX wa_outbox_meta_idx ON wa_outbox (meta_id) WHERE meta_id IS NOT NULL;

-- Estado da conversa por telefone (ex.: esperando o texto de uma nota).
CREATE TABLE wa_state (
    phone       TEXT PRIMARY KEY,
    state       JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- wa_messages (0001) foi substituída por wa_inbox e wa_outbox.
DROP TABLE wa_messages;

ALTER TABLE care_notes ADD COLUMN source TEXT NOT NULL DEFAULT 'app' CHECK (source IN ('app', 'whatsapp', 'admin'));
