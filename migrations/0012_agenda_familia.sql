-- A família cuida da agenda do idoso (Home Care): muda a rotina da semana, pede plantão extra e cancela com
-- antecedência pelo app. A Dona Claudia convida sozinha quem está livre e perto; a central só entra no que é
-- crítico (mudança em cima da hora, enfermagem, plantão sem ninguém perto do início).
-- Ligado por padrão; a coordenação desliga por idoso quando o caso pede (cuidado complexo, família em conflito).
ALTER TABLE patients ADD COLUMN family_schedules BOOLEAN NOT NULL DEFAULT true;
