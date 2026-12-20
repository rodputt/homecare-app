-- Perfil do profissional (cuidadora, enfermagem, diarista): foto, apresentação e as respostas da entrevista.
-- As respostas ficam num JSONB validado pelo catálogo em homecare/profile.py (só valores conhecidos entram),
-- para que perguntas novas não precisem de migração. A foto é pequena (quadrada, 640 px, JPEG sem metadados)
-- e fica no próprio banco: não depende do S3 estar configurado.
ALTER TABLE caregivers
    ADD COLUMN photo            BYTEA,
    ADD COLUMN photo_updated_at TIMESTAMPTZ,
    ADD COLUMN bio              TEXT CHECK (bio IS NULL OR length(bio) <= 600),
    ADD COLUMN profile          JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN profile_done_at  TIMESTAMPTZ;
