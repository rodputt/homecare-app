-- Perfil do idoso (ou da casa, na limpeza), preenchido pela família numa entrevista curta com a Dona Claudia.
-- Mesmo desenho do perfil do profissional (0009): respostas num JSONB validado pelo catálogo em
-- homecare/elder.py, foto quadrada pequena no próprio banco, e um texto livre "sobre".
ALTER TABLE patients
    ADD COLUMN photo            BYTEA,
    ADD COLUMN photo_updated_at TIMESTAMPTZ,
    ADD COLUMN about            TEXT CHECK (about IS NULL OR length(about) <= 800),
    ADD COLUMN profile          JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN profile_done_at  TIMESTAMPTZ,
    ADD COLUMN profile_by       BIGINT REFERENCES users(id);
