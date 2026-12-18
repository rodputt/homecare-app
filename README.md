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
| 1 | Esquema completo, login Google de admin, idosos, planos semanais, cuidadores, geração de plantões, escala com regras, agenda e buracos | Pronto |
| 2 | WhatsApp (convite, login por código, convocação, lembretes, check-in, tarefas, notas, ocorrências, alertas), fotos no S3 | Pronto |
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

## WhatsApp

O webhook só grava (`wa_inbox`); o worker processa as mensagens e envia a fila (`wa_outbox`) a cada 30 s.
Dentro da janela de 24h, as mensagens saem como texto com botões; fora dela, como template aprovado
(lista em [docs/whatsapp-templates.md](docs/whatsapp-templates.md)). Sem `WA_TOKEN`, tudo funciona em modo
simulado, e o admin testa o bot pelo simulador.

Comandos do cuidador: `AGENDA`, `CHEGUEI`, `SAÍ`, `TAREFAS`, `NOTA texto`, `OCORRÊNCIA texto` (começando
com URGENTE vira gravidade alta e avisa a família responsável), `EXTRATO`, `AJUDA`. Foto durante o plantão
vira nota com foto; localização completa o check-in. Botões das mensagens aceitam/recusam convocação,
confirmam o lembrete ("Não vou conseguir" devolve o plantão para os buracos e avisa a coordenação) e marcam tarefas.

O worker manda: convocação, lembrete na véspera e 2h antes, aviso de falta de check-in (15 min ao
cuidador, 30 min à coordenação), falta registrada quando o plantão termina sem check-in, alerta de
buraco a menos de 24h e 6h, e o resumo do dia para os familiares que pediram (a partir das 20h).
Mensagens de familiares são repassadas à coordenação.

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
| `GET /my/today` | cuidador: plantão atual com tarefas, convocações pendentes, próximos 7 dias |
| `POST /shifts/{id}/check-in`, `/check-out` | cuidador (lat/lng opcionais); a equipe ajusta com `at` e `reason` |
| `GET /shifts/{id}/record`, `POST /shifts/{id}/tasks/{task}/done`, `POST /shifts/{id}/notes` (JSON ou foto multipart), `GET /notes/{id}/photo` | cuidador do plantão e equipe |
| `POST /shifts/{id}/incidents`, `GET /incidents?open=1`, `POST /incidents/{id}/resolve` | cuidador registra; equipe acompanha |
| `POST /users/{id}/invite` | equipe (só o admin convida admin/coordenador) |
| `GET /whatsapp/status`, `/whatsapp/outbox`, `/whatsapp/inbox`, `POST /whatsapp/simulate` | admin (o simulador só funciona sem WhatsApp configurado) |

Fora de `/api/v1`, sem login: `POST /auth/code/request` e `/auth/code/verify` (código de 6 dígitos por
WhatsApp ou e-mail), `GET /auth/invite/{token}` e `POST /auth/invite/{token}/accept`,
e o webhook `GET/POST /webhooks/whatsapp`.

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
