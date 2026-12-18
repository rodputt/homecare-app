-- Localização: endereço convertido em coordenadas e posição ao vivo do cuidador (opcional).
-- geo_source diz de onde vieram lat/lng: digitado pela coordenação (manual) ou achado pelo endereço (address).
ALTER TABLE caregivers
    ADD COLUMN geo_source      TEXT CHECK (geo_source IN ('manual', 'address')),
    ADD COLUMN share_location  BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN last_lat        DOUBLE PRECISION,
    ADD COLUMN last_lng        DOUBLE PRECISION,
    ADD COLUMN last_accuracy_m INTEGER,
    ADD COLUMN last_seen_at    TIMESTAMPTZ,
    ADD COLUMN last_source     TEXT CHECK (last_source IN ('app', 'whatsapp', 'checkin'));

ALTER TABLE patients
    ADD COLUMN geo_source TEXT CHECK (geo_source IN ('manual', 'address'));

-- Distância entre o celular e a casa do idoso no check-in e no check-out (prova de presença).
ALTER TABLE attendances
    ADD COLUMN check_in_distance_m  INTEGER,
    ADD COLUMN check_out_distance_m INTEGER;
