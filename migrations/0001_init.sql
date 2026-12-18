-- Home Care: esquema inicial.
-- O centro do modelo é a separação entre o plano semanal do idoso (care_plans + care_plan_slots)
-- e os plantões concretos (shifts) gerados a partir dele.
-- Convenções: horários em timestamptz; horas do dia em minutos desde 00:00 (0..1440);
-- dia da semana ISO (1 = segunda ... 7 = domingo); dinheiro em centavos (inteiro).

-- btree_gist: criada em 0000_extensions.sql.

CREATE TABLE agencies (
    id          BIGSERIAL PRIMARY KEY,
    name        TEXT NOT NULL,
    cnpj        TEXT,
    timezone    TEXT NOT NULL DEFAULT 'America/Sao_Paulo',
    settings    JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id                 BIGSERIAL PRIMARY KEY,
    agency_id          BIGINT NOT NULL REFERENCES agencies(id),
    role               TEXT NOT NULL CHECK (role IN ('admin', 'coordinator', 'caregiver', 'family')),
    name               TEXT NOT NULL,
    email              TEXT CHECK (email = lower(email)),
    phone              TEXT CHECK (phone ~ '^\+[1-9][0-9]{7,14}$'),
    google_sub         TEXT,
    password_hash      TEXT,
    email_verified_at  TIMESTAMPTZ,
    phone_verified_at  TIMESTAMPTZ,
    status             TEXT NOT NULL DEFAULT 'invited' CHECK (status IN ('invited', 'active', 'disabled')),
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (email IS NOT NULL OR phone IS NOT NULL OR google_sub IS NOT NULL)
);
CREATE UNIQUE INDEX users_email_key ON users (email) WHERE email IS NOT NULL;
CREATE UNIQUE INDEX users_phone_key ON users (phone) WHERE phone IS NOT NULL;
CREATE UNIQUE INDEX users_google_sub_key ON users (google_sub) WHERE google_sub IS NOT NULL;
CREATE INDEX users_agency_role_idx ON users (agency_id, role);

-- Quem pode atender cada categoria de plantão fica no código (scheduling.CAN_COVER).
CREATE TABLE caregivers (
    user_id             BIGINT PRIMARY KEY REFERENCES users(id),
    agency_id           BIGINT NOT NULL REFERENCES agencies(id),
    employment_type     TEXT NOT NULL DEFAULT 'clt_intermitente'
                        CHECK (employment_type IN ('clt_intermitente', 'clt', 'autonomo')),
    category            TEXT NOT NULL CHECK (category IN ('cuidador', 'tecnico_enfermagem', 'enfermeiro')),
    cpf                 TEXT,
    coren               TEXT,
    hourly_rate_cents   INTEGER CHECK (hourly_rate_cents >= 0),
    address             TEXT,
    lat                 DOUBLE PRECISION,
    lng                 DOUBLE PRECISION,
    max_weekly_minutes  INTEGER NOT NULL DEFAULT 2400 CHECK (max_weekly_minutes BETWEEN 0 AND 10080),
    max_daily_minutes   INTEGER NOT NULL DEFAULT 480 CHECK (max_daily_minutes BETWEEN 0 AND 1440),
    min_rest_minutes    INTEGER NOT NULL DEFAULT 660 CHECK (min_rest_minutes BETWEEN 0 AND 1440),
    skills              TEXT[] NOT NULL DEFAULT '{}',
    active              BOOLEAN NOT NULL DEFAULT true,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Técnicos e enfermeiros precisam de Coren.
    CHECK (category = 'cuidador' OR coren IS NOT NULL)
);
CREATE INDEX caregivers_agency_idx ON caregivers (agency_id, category) WHERE active;

CREATE TABLE caregiver_availability (
    id            BIGSERIAL PRIMARY KEY,
    caregiver_id  BIGINT NOT NULL REFERENCES caregivers(user_id) ON DELETE CASCADE,
    weekday       SMALLINT NOT NULL CHECK (weekday BETWEEN 1 AND 7),
    start_minute  SMALLINT NOT NULL CHECK (start_minute BETWEEN 0 AND 1439),
    end_minute    SMALLINT NOT NULL CHECK (end_minute BETWEEN 1 AND 1440),
    CHECK (end_minute > start_minute)
);
CREATE INDEX caregiver_availability_idx ON caregiver_availability (caregiver_id, weekday);

CREATE TABLE caregiver_time_off (
    id            BIGSERIAL PRIMARY KEY,
    caregiver_id  BIGINT NOT NULL REFERENCES caregivers(user_id) ON DELETE CASCADE,
    starts_at     TIMESTAMPTZ NOT NULL,
    ends_at       TIMESTAMPTZ NOT NULL,
    reason        TEXT,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (ends_at > starts_at)
);
CREATE INDEX caregiver_time_off_idx ON caregiver_time_off (caregiver_id, starts_at);

-- Dados de saúde do idoso entram na fase 2, criptografados na aplicação.
CREATE TABLE patients (
    id          BIGSERIAL PRIMARY KEY,
    agency_id   BIGINT NOT NULL REFERENCES agencies(id),
    name        TEXT NOT NULL,
    birth_date  DATE,
    cpf         TEXT,
    address     TEXT,
    lat         DOUBLE PRECISION,
    lng         DOUBLE PRECISION,
    care_level  TEXT,
    notes       TEXT,
    status      TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'discharged')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX patients_agency_idx ON patients (agency_id, status);

CREATE TABLE patient_contacts (
    id                      BIGSERIAL PRIMARY KEY,
    patient_id              BIGINT NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
    user_id                 BIGINT REFERENCES users(id),
    name                    TEXT NOT NULL,
    phone                   TEXT CHECK (phone ~ '^\+[1-9][0-9]{7,14}$'),
    relation                TEXT,
    is_responsible          BOOLEAN NOT NULL DEFAULT false,
    receives_daily_summary  BOOLEAN NOT NULL DEFAULT false,
    consent_at              TIMESTAMPTZ,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX patient_contacts_patient_idx ON patient_contacts (patient_id);

-- Cada mudança no plano cria uma versão nova; a anterior ganha valid_to.
CREATE TABLE care_plans (
    id          BIGSERIAL PRIMARY KEY,
    agency_id   BIGINT NOT NULL REFERENCES agencies(id),
    patient_id  BIGINT NOT NULL REFERENCES patients(id),
    valid_from  DATE NOT NULL,
    valid_to    DATE,
    notes       TEXT,
    created_by  BIGINT REFERENCES users(id),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (valid_to IS NULL OR valid_to >= valid_from)
);
CREATE INDEX care_plans_patient_idx ON care_plans (patient_id, valid_from);

CREATE TABLE care_plan_slots (
    id                      BIGSERIAL PRIMARY KEY,
    care_plan_id            BIGINT NOT NULL REFERENCES care_plans(id) ON DELETE CASCADE,
    weekday                 SMALLINT NOT NULL CHECK (weekday BETWEEN 1 AND 7),
    start_minute            SMALLINT NOT NULL CHECK (start_minute BETWEEN 0 AND 1439),
    duration_minutes        SMALLINT NOT NULL CHECK (duration_minutes BETWEEN 15 AND 1440),
    required_category       TEXT NOT NULL CHECK (required_category IN ('cuidador', 'tecnico_enfermagem', 'enfermeiro')),
    headcount               SMALLINT NOT NULL DEFAULT 1 CHECK (headcount BETWEEN 1 AND 5),
    preferred_caregiver_id  BIGINT REFERENCES caregivers(user_id)
);
CREATE INDEX care_plan_slots_plan_idx ON care_plan_slots (care_plan_id);

CREATE TABLE care_tasks (
    id                BIGSERIAL PRIMARY KEY,
    care_plan_id      BIGINT NOT NULL REFERENCES care_plans(id) ON DELETE CASCADE,
    title             TEXT NOT NULL,
    suggested_minute  SMALLINT CHECK (suggested_minute BETWEEN 0 AND 1439),
    required          BOOLEAN NOT NULL DEFAULT true,
    position          SMALLINT NOT NULL DEFAULT 0
);

-- Ciclo de vida: open -> offered -> confirmed -> in_progress -> completed -> approved -> paid;
-- saídas: cancelled (só antes do check-in), no_show, disputed. Transições em homecare/shifts.py.
CREATE TABLE shifts (
    id                 BIGSERIAL PRIMARY KEY,
    agency_id          BIGINT NOT NULL REFERENCES agencies(id),
    patient_id         BIGINT NOT NULL REFERENCES patients(id),
    slot_id            BIGINT REFERENCES care_plan_slots(id) ON DELETE SET NULL,
    seq                SMALLINT NOT NULL DEFAULT 1,
    starts_at          TIMESTAMPTZ NOT NULL,
    ends_at            TIMESTAMPTZ NOT NULL,
    required_category  TEXT NOT NULL CHECK (required_category IN ('cuidador', 'tecnico_enfermagem', 'enfermeiro')),
    caregiver_id       BIGINT REFERENCES caregivers(user_id),
    status             TEXT NOT NULL DEFAULT 'open' CHECK (status IN (
                           'open', 'offered', 'confirmed', 'in_progress', 'completed',
                           'approved', 'paid', 'cancelled', 'no_show', 'disputed')),
    cancel_reason      TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (ends_at > starts_at),
    CHECK (status IN ('open', 'cancelled') OR caregiver_id IS NOT NULL),
    -- Um cuidador nunca tem dois plantões sobrepostos (plantões cancelados não contam).
    CONSTRAINT shifts_no_caregiver_overlap EXCLUDE USING gist (
        caregiver_id WITH =, tstzrange(starts_at, ends_at) WITH &&
    ) WHERE (caregiver_id IS NOT NULL AND status NOT IN ('cancelled', 'no_show'))
);
-- Gerar a agenda duas vezes não duplica plantões.
CREATE UNIQUE INDEX shifts_slot_occurrence_key ON shifts (slot_id, starts_at, seq) WHERE slot_id IS NOT NULL;
CREATE INDEX shifts_agency_time_idx ON shifts (agency_id, starts_at);
CREATE INDEX shifts_caregiver_time_idx ON shifts (caregiver_id, starts_at) WHERE caregiver_id IS NOT NULL;
CREATE INDEX shifts_patient_time_idx ON shifts (patient_id, starts_at);

-- Convocações. No contrato intermitente, cada linha é a prova da convocação e da resposta.
CREATE TABLE shift_offers (
    id             BIGSERIAL PRIMARY KEY,
    shift_id       BIGINT NOT NULL REFERENCES shifts(id),
    caregiver_id   BIGINT NOT NULL REFERENCES caregivers(user_id),
    channel        TEXT NOT NULL CHECK (channel IN ('whatsapp', 'app', 'phone', 'admin')),
    sent_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at     TIMESTAMPTZ,
    response       TEXT NOT NULL DEFAULT 'pending' CHECK (response IN ('pending', 'accepted', 'declined', 'expired', 'withdrawn')),
    responded_at   TIMESTAMPTZ,
    recorded_by    BIGINT REFERENCES users(id),
    wa_message_id  TEXT
);
CREATE INDEX shift_offers_shift_idx ON shift_offers (shift_id);
CREATE INDEX shift_offers_pending_idx ON shift_offers (caregiver_id) WHERE response = 'pending';

CREATE TABLE attendances (
    shift_id       BIGINT PRIMARY KEY REFERENCES shifts(id),
    check_in_at    TIMESTAMPTZ,
    check_in_lat   DOUBLE PRECISION,
    check_in_lng   DOUBLE PRECISION,
    check_out_at   TIMESTAMPTZ,
    check_out_lat  DOUBLE PRECISION,
    check_out_lng  DOUBLE PRECISION,
    method         TEXT CHECK (method IN ('whatsapp', 'app', 'admin')),
    adjusted_by    BIGINT REFERENCES users(id),
    adjust_reason  TEXT,
    CHECK (check_out_at IS NULL OR check_in_at IS NULL OR check_out_at > check_in_at)
);

CREATE TABLE task_completions (
    id         BIGSERIAL PRIMARY KEY,
    shift_id   BIGINT NOT NULL REFERENCES shifts(id),
    task_id    BIGINT NOT NULL REFERENCES care_tasks(id),
    done_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    note       TEXT,
    UNIQUE (shift_id, task_id)
);

CREATE TABLE care_notes (
    id          BIGSERIAL PRIMARY KEY,
    shift_id    BIGINT NOT NULL REFERENCES shifts(id),
    author_id   BIGINT NOT NULL REFERENCES users(id),
    body        TEXT,
    photo_key   TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (body IS NOT NULL OR photo_key IS NOT NULL)
);

CREATE TABLE incidents (
    id           BIGSERIAL PRIMARY KEY,
    shift_id     BIGINT NOT NULL REFERENCES shifts(id),
    reported_by  BIGINT NOT NULL REFERENCES users(id),
    severity     TEXT NOT NULL CHECK (severity IN ('low', 'medium', 'high')),
    description  TEXT NOT NULL,
    notified_at  TIMESTAMPTZ,
    resolved_at  TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE pay_periods (
    id         BIGSERIAL PRIMARY KEY,
    agency_id  BIGINT NOT NULL REFERENCES agencies(id),
    starts_on  DATE NOT NULL,
    ends_on    DATE NOT NULL,
    status     TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'paid')),
    closed_at  TIMESTAMPTZ,
    CHECK (ends_on >= starts_on),
    UNIQUE (agency_id, starts_on)
);

-- O que a empresa deve por plantão. Nunca é apagado; correção entra como novo item.
-- No intermitente (CLT art. 452-A), cada pagamento inclui férias + 1/3, 13º e DSR proporcionais.
CREATE TABLE pay_items (
    id                    BIGSERIAL PRIMARY KEY,
    agency_id             BIGINT NOT NULL REFERENCES agencies(id),
    shift_id              BIGINT REFERENCES shifts(id),
    caregiver_id          BIGINT NOT NULL REFERENCES caregivers(user_id),
    pay_period_id         BIGINT REFERENCES pay_periods(id),
    minutes               INTEGER NOT NULL,
    base_cents            INTEGER NOT NULL,
    vacation_cents        INTEGER NOT NULL DEFAULT 0,
    vacation_bonus_cents  INTEGER NOT NULL DEFAULT 0,
    thirteenth_cents      INTEGER NOT NULL DEFAULT 0,
    dsr_cents             INTEGER NOT NULL DEFAULT 0,
    total_cents           INTEGER NOT NULL,
    status                TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'paid', 'disputed', 'void')),
    corrects_item_id      BIGINT REFERENCES pay_items(id),
    approved_by           BIGINT REFERENCES users(id),
    approved_at           TIMESTAMPTZ,
    paid_at               TIMESTAMPTZ,
    payment_ref           TEXT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX pay_items_caregiver_idx ON pay_items (caregiver_id, status);

CREATE TABLE disputes (
    id           BIGSERIAL PRIMARY KEY,
    agency_id    BIGINT NOT NULL REFERENCES agencies(id),
    shift_id     BIGINT REFERENCES shifts(id),
    pay_item_id  BIGINT REFERENCES pay_items(id),
    opened_by    BIGINT NOT NULL REFERENCES users(id),
    reason       TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'accepted', 'rejected')),
    resolution   TEXT,
    resolved_by  BIGINT REFERENCES users(id),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at  TIMESTAMPTZ,
    CHECK (shift_id IS NOT NULL OR pay_item_id IS NOT NULL)
);

CREATE TABLE documents (
    id          BIGSERIAL PRIMARY KEY,
    agency_id   BIGINT NOT NULL REFERENCES agencies(id),
    owner_id    BIGINT REFERENCES users(id),
    patient_id  BIGINT REFERENCES patients(id),
    kind        TEXT NOT NULL,
    s3_key      TEXT NOT NULL,
    version     TEXT,
    accepted_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE consents (
    id            BIGSERIAL PRIMARY KEY,
    user_id       BIGINT REFERENCES users(id),
    contact_id    BIGINT REFERENCES patient_contacts(id),
    purpose       TEXT NOT NULL,
    terms_version TEXT NOT NULL,
    granted_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at    TIMESTAMPTZ,
    CHECK (user_id IS NOT NULL OR contact_id IS NOT NULL)
);

CREATE TABLE wa_messages (
    id             BIGSERIAL PRIMARY KEY,
    agency_id      BIGINT NOT NULL REFERENCES agencies(id),
    direction      TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    phone          TEXT NOT NULL,
    template       TEXT,
    meta_id        TEXT UNIQUE,
    shift_id       BIGINT REFERENCES shifts(id),
    offer_id       BIGINT REFERENCES shift_offers(id),
    status         TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE audit_log (
    id          BIGSERIAL PRIMARY KEY,
    agency_id   BIGINT REFERENCES agencies(id),
    actor_id    BIGINT REFERENCES users(id),
    action      TEXT NOT NULL,
    entity      TEXT NOT NULL,
    entity_id   BIGINT,
    before      JSONB,
    after       JSONB,
    at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX audit_log_entity_idx ON audit_log (entity, entity_id);
