-- Linhas de serviço: o mesmo motor atende cuidado (Eça Home Care) e limpeza (Eça Cleaner).
-- A linha mora no cliente (patients.service_line) e na categoria do profissional: diarista é limpeza,
-- cuidador/técnico/enfermeiro é cuidado. Uma diarista nunca cobre plantão de cuidado, e o inverso também não.

ALTER TABLE patients
    ADD COLUMN service_line TEXT NOT NULL DEFAULT 'care' CHECK (service_line IN ('care', 'cleaning')),
    ADD COLUMN billing_visit_cents INTEGER CHECK (billing_visit_cents >= 0);
CREATE INDEX patients_agency_line_idx ON patients (agency_id, service_line);

ALTER TABLE caregivers DROP CONSTRAINT caregivers_category_check;
ALTER TABLE caregivers ADD CONSTRAINT caregivers_category_check
    CHECK (category IN ('cuidador', 'tecnico_enfermagem', 'enfermeiro', 'diarista'));
-- Coren só para técnico e enfermeiro.
ALTER TABLE caregivers DROP CONSTRAINT caregivers_check;
ALTER TABLE caregivers ADD CONSTRAINT caregivers_coren_check
    CHECK (category IN ('cuidador', 'diarista') OR coren IS NOT NULL);

ALTER TABLE care_plan_slots DROP CONSTRAINT care_plan_slots_required_category_check;
ALTER TABLE care_plan_slots ADD CONSTRAINT care_plan_slots_required_category_check
    CHECK (required_category IN ('cuidador', 'tecnico_enfermagem', 'enfermeiro', 'diarista'));

ALTER TABLE shifts DROP CONSTRAINT shifts_required_category_check;
ALTER TABLE shifts ADD CONSTRAINT shifts_required_category_check
    CHECK (required_category IN ('cuidador', 'tecnico_enfermagem', 'enfermeiro', 'diarista'));

-- Fatura por visita (limpeza): quantas visitas e o preço de cada uma. No cuidado continua por hora.
ALTER TABLE invoices
    ADD COLUMN visits      INTEGER CHECK (visits >= 0),
    ADD COLUMN visit_cents INTEGER CHECK (visit_cents >= 0);
