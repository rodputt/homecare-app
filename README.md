# homecare-app

Central de operação para uma empresa de home care: administradores cadastram idosos e o plano de cuidado
semanal de cada um, o sistema gera os plantões e ajuda a escalar cuidadores e profissionais de enfermagem,
e cada plantão guarda convocação, presença e pagamento com trilha de auditoria.

Plano do sistema: [Plano do sistema Home Care](https://claude.ai/artifact/6KLEy5JiqGKJ7ncqK9ZYrm).
Decisões tomadas: cuidadores registrados pela CLT no **contrato intermitente** (art. 452-A); atendimento
por **cuidadores e enfermagem**; repasses feitos só pelo admin.

Back-end em Flask + PostgreSQL no Heroku, montado com os skills de
[rodputt/flask_skills](https://github.com/rodputt/flask_skills): `heroku_app.py` e `migrate.py`
(heroku-deploy) e `google_login.py` (google-login) são cópias desses skills.

## Fases

| Fase | Conteúdo | Situação |
| --- | --- | --- |
| 1 | Esquema completo, login Google de admin, idosos, planos semanais, cuidadores, geração de plantões, escala com regras, agenda e buracos | Este código |
| 2 | WhatsApp (convite, login por código, convocação, check-in, tarefas, notas, ocorrências), fotos no S3 | A fazer |
| 3 | Aprovação de horas, cálculo do intermitente, fechamento, repasse por Pix, contestações, resumo para a família | A fazer |
| 4 | Front-end | A fazer |

## Como o motor de agenda funciona

- O **plano semanal** (`care_plans` + `care_plan_slots`) diz o que deve acontecer toda semana:
  "segunda a sexta, 07:00, 8h, 1 cuidador". Cada mudança cria uma versão nova a partir de uma data.
- O **worker** gera os **plantões** (`shifts`) dos próximos 28 dias. É idempotente: o índice único
  `(slot_id, starts_at, seq)` impede duplicatas.
- **Quem pode atender:** técnico cobre plantão de cuidador, enfermeiro cobre plantão de técnico; nunca o
  inverso (`homecare/scheduling.py`, `CAN_COVER`).
- **Bloqueios** ao escalar: categoria, inativo, folga, sobreposição, fora da disponibilidade, limite
  semanal (40h, PL 6.073/2025), limite por jornada (8h) e descanso de 11h entre jornadas (CLT art. 66).
  Só o admin pode forçar, com motivo, e isso vai para a auditoria. Sobreposição nunca passa: o banco
  tem um `EXCLUDE USING gist`.
- **Convocação** (intermitente): sem `confirmed`, a escala cria uma convocação pendente com prazo de um
  dia útil; o worker expira as vencidas e o plantão volta a abrir. Convocação com menos de 3 dias gera aviso.
- **Status** do plantão só muda por `transition()` (`homecare/shifts.py`): plantão com check-in nunca
  volta para cancelado.

## API (`/api/v1`)

| Rota | Quem |
| --- | --- |
| `GET /me` | qualquer conta |
| `GET/POST /staff` | admin |
| `GET/POST /caregivers`, `GET/PATCH /caregivers/{id}`, `PUT /caregivers/{id}/availability`, `POST /caregivers/{id}/time-off` | admin e coordenador (o cuidador edita a própria disponibilidade) |
| `GET/POST /patients`, `GET/PATCH /patients/{id}`, `POST /patients/{id}/contacts` | admin e coordenador |
| `GET/POST /patients/{id}/care-plan`, `GET /patients/{id}/care-plans` | admin e coordenador |
| `GET /schedule?from=&to=&patient_id=&caregiver_id=` | equipe; o cuidador vê só os seus |
| `GET /schedule/gaps?days=14`, `POST /schedule/generate` | equipe; gerar é só admin |
| `POST /shifts`, `GET /shifts/{id}`, `GET /shifts/{id}/candidates` | equipe |
| `POST /shifts/{id}/assign`, `/response`, `/release`, `/cancel` | equipe; o cuidador responde à própria convocação |

Mudanças de estado exigem `Content-Type: application/json` e recusam `Origin` de outro host (proteção
contra CSRF, já que a sessão é um cookie). Horários em ISO 8601 com fuso; horas do plano em `HH:MM`;
dia da semana ISO (1 = segunda).

## Rodar localmente

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # preencha DATABASE_URL, SECRET_KEY, ADMIN_EMAILS e o cliente Google
python migrate.py
flask --app app run --port 5000 # em outro terminal: python worker.py
```

O primeiro login Google com um e-mail de `ADMIN_EMAILS` cria a empresa e o admin. Os demais membros da
equipe são cadastrados pelo admin em `POST /api/v1/staff` e ativados no primeiro login.

## Testes

```sh
python -m pytest -q                                   # regras puras
TEST_DATABASE_URL=postgresql://.../homecare_test python -m pytest -q   # tudo (apaga o esquema!)
```

## Deploy no Heroku

Siga o skill `heroku-deploy` do flask_skills: `app.json` e `Procfile` já trazem `release` (migrações),
`web` e `worker`. Config vars: `SECRET_KEY`, `BASE_URL`, `ADMIN_EMAILS`, `GOOGLE_OAUTH_CLIENT_ID`,
`GOOGLE_OAUTH_CLIENT_SECRET`.
