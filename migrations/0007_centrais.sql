-- Centrais separadas: cada admin ou coordenador pode ser só da central de cuidado ou só da de limpeza.
-- NULL = vê as duas (o dono da empresa). Profissionais e famílias não usam esta coluna.
ALTER TABLE users ADD COLUMN service_line TEXT CHECK (service_line IN ('care', 'cleaning'));

-- Períodos de pagamento separados por central: cada uma fecha e paga a própria equipe.
-- Os períodos que já existem eram todos do cuidado (a limpeza começou depois).
ALTER TABLE pay_periods ADD COLUMN service_line TEXT NOT NULL DEFAULT 'care'
    CHECK (service_line IN ('care', 'cleaning'));
ALTER TABLE pay_periods DROP CONSTRAINT pay_periods_agency_id_starts_on_key;
ALTER TABLE pay_periods ADD CONSTRAINT pay_periods_line_start_key UNIQUE (agency_id, service_line, starts_on);
