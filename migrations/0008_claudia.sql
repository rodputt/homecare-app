-- Memória curta da Dona Claudia (camada de LLM): o que a pessoa disse e o que ela respondeu, só texto.
-- Serve para o modelo entender "e amanhã?" depois de "minha agenda". O bot usa só as últimas 12 horas;
-- o worker apaga o que passa de 30 dias.
CREATE TABLE wa_chat (
    id          BIGSERIAL PRIMARY KEY,
    phone       TEXT NOT NULL,
    role        TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content     TEXT NOT NULL,
    meta        JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX wa_chat_phone_idx ON wa_chat (phone, id);
CREATE INDEX wa_chat_created_idx ON wa_chat (created_at);
