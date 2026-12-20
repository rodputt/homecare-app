"""Dados e contas de demonstração (e-mails @homecare.test).

    python seed.py                       # cria admin, coordenação, 4 profissionais, 3 idosos, planos,
                                         # escala das próximas semanas, histórico pago e um plantão "agora";
                                         # e a limpeza (Eça Cleaner): 2 diaristas, 2 casas e o cliente Marcos.
                                         # Num banco que já tem a demonstração, só acrescenta a limpeza.
    SEED_ADMIN_EMAIL=voce@gmail.com python seed.py   # também cadastra seu e-mail como admin (login Google)

Demo no WhatsApp de verdade (número de teste da Meta): troque os telefones fictícios pelos celulares que
você verificou no painel da Meta. Funciona também depois do seed (só atualiza os telefones):
    SEED_CAREGIVER_PHONE=+55119... python seed.py    # vira o celular da Ana Souza (cuidadora)
    SEED_ADMIN_PHONE=+55119...     python seed.py    # vira o celular do Admin (teste): alertas e BURACOS
    SEED_FAMILY_PHONE=+55119...    python seed.py    # vira o celular da família (Rita, sobrinha da Dona Lúcia)
Rodar de novo num banco que já tem as contas também define o valor por hora e o pagador (CPF de teste) dos
idosos da demonstração, para testar a cobrança das famílias.
Lembre de colocar os mesmos números (só dígitos) em WA_ALLOWED_PEERS.

Com DEMO_MODE=1, a tela /entrar mostra as contas de teste para entrar com um clique.
Nunca use DEMO_MODE=1 num app com dados reais. Rodar de novo não duplica: o script para se já houver contas de teste.
Usa a própria API (mesmas validações do painel), com o WhatsApp em modo simulado.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

TZ = ZoneInfo("America/Sao_Paulo")
DOMAIN = "@homecare.test"

CAREGIVERS = [
    {"name": "Ana Souza", "phone": "+5511900000001", "email": "ana" + DOMAIN, "category": "cuidador",
     "hourly_rate_cents": 2500, "pix_key": "ana.pix" + DOMAIN, "pix_key_type": "EMAIL",
     "address": "Rua Cardeal Arcoverde, 100, Pinheiros", "lat": -23.5615, "lng": -46.6820},
    {"name": "Bruno Lima", "phone": "+5511900000002", "email": "bruno" + DOMAIN, "category": "cuidador",
     "hourly_rate_cents": 2300, "address": "Rua Augusta, 900, Consolação", "lat": -23.5534, "lng": -46.6577},
    {"name": "Carla Dias", "phone": "+5511900000003", "email": "carla" + DOMAIN, "category": "tecnico_enfermagem",
     "coren": "SP-123456-TE", "hourly_rate_cents": 3200, "address": "Rua Vergueiro, 2000, Vila Mariana",
     "lat": -23.5869, "lng": -46.6347},
    {"name": "Diego Rocha", "phone": "+5511900000004", "email": "diego" + DOMAIN, "category": "enfermeiro",
     "coren": "SP-654321-ENF", "hourly_rate_cents": 4800, "address": "Av. Paulista, 1500, Bela Vista",
     "lat": -23.5614, "lng": -46.6559},
]

PATIENTS = [
    {"patient": {"name": "Dona Maria Oliveira", "birth_date": "1938-04-12", "address": "Rua Teodoro Sampaio, 500, Pinheiros",
                 "lat": -23.5629, "lng": -46.6825, "care_level": "Dependência parcial",
                 "notes": "Hipertensa. Usa andador. Gosta de rádio pela manhã."},
     "contact": {"name": "Carla Oliveira (filha)", "phone": "+5511955550001", "relation": "filha", "is_responsible": True,
                 "receives_daily_summary": True},
     "slots": [{"weekday": d, "start": "07:00", "duration_minutes": 480, "category": "cuidador"} for d in range(1, 8)]
              + [{"weekday": d, "start": "15:00", "duration_minutes": 480, "category": "cuidador"} for d in range(1, 6)],
     "tasks": [{"title": "Medicação da manhã", "suggested_time": "08:00"}, {"title": "Banho assistido", "suggested_time": "09:30"},
               {"title": "Almoço e hidratação", "suggested_time": "12:00"},
               {"title": "Caminhada leve", "suggested_time": "16:00", "required": False}]},
    {"patient": {"name": "Seu João Batista", "birth_date": "1945-09-30", "address": "Rua Domingos de Morais, 1200, Vila Mariana",
                 "lat": -23.5895, "lng": -46.6370, "care_level": "Pós-operatório",
                 "notes": "Curativo diário na perna esquerda. Diabético."},
     "contact": {"name": "Pedro Batista (filho)", "phone": "+5511955550002", "relation": "filho", "is_responsible": True},
     "slots": [{"weekday": d, "start": "08:00", "duration_minutes": 240, "category": "tecnico_enfermagem"} for d in range(1, 6)],
     "tasks": [{"title": "Glicemia capilar", "suggested_time": "08:15"}, {"title": "Curativo", "suggested_time": "09:00"},
               {"title": "Insulina conforme prescrição", "suggested_time": "11:30"}]},
    {"patient": {"name": "Dona Lúcia Fernandes", "birth_date": "1932-01-20", "address": "Alameda Santos, 800, Cerqueira César",
                 "lat": -23.5650, "lng": -46.6530, "care_level": "Alzheimer moderado",
                 "notes": "Agitação à noite. Não deixar sozinha."},
     "contact": {"name": "Rita Fernandes (sobrinha)", "phone": "+5511955550003", "relation": "sobrinha",
                 "is_responsible": True, "receives_daily_summary": True},
     "slots": [{"weekday": d, "start": "22:00", "duration_minutes": 480, "category": "cuidador"} for d in (1, 3, 5)]
              + [{"weekday": 6, "start": "10:00", "duration_minutes": 120, "category": "enfermeiro"}],
     "tasks": [{"title": "Medicação da noite", "suggested_time": "22:30"}, {"title": "Ronda de conforto", "suggested_time": "02:00"}]},
]

# Disponibilidade semanal (início, fim) de cada profissional.
AVAIL = {
    "Ana Souza": [(d, "06:00", "24:00") for d in range(1, 8)],
    "Bruno Lima": [(d, "06:00", "24:00") for d in range(1, 8)] + [(d, "00:00", "07:00") for d in range(1, 8)],
    "Carla Dias": [(d, "07:00", "19:00") for d in range(1, 7)],
    "Diego Rocha": [(d, "08:00", "18:00") for d in range(1, 7)],
}


# Cobrança das famílias: valor por hora de cada idoso e quem paga (CPFs de teste, com dígitos válidos).
BILLING = {
    "Dona Maria Oliveira": (4500, "Carla Oliveira (filha)", "15201460194"),
    "Seu João Batista": (7000, "Pedro Batista (filho)", "57081111513"),
    "Dona Lúcia Fernandes": (4800, "Rita Fernandes (sobrinha)", "05836142726"),
}


def apply_demo_billing(db) -> int:
    """Valor por hora e pagador de cada idoso da demonstração, sem mexer no que o admin já definiu."""
    n = 0
    for patient, (rate, contact, cpf) in BILLING.items():
        rows = db.query("UPDATE patients SET billing_hourly_cents = %s WHERE name = %s AND billing_hourly_cents IS NULL "
                        "RETURNING id", (rate, patient))
        n += len(rows)
        db.query("UPDATE patient_contacts pc SET is_payer = true, cpf_cnpj = %s, "
                 "email = coalesce(pc.email, %s) FROM patients p WHERE p.id = pc.patient_id AND p.name = %s "
                 "AND pc.name = %s AND NOT EXISTS (SELECT 1 FROM patient_contacts o WHERE o.patient_id = p.id AND o.is_payer)",
                 (cpf, contact.split(" ")[0].lower() + ".familia" + DOMAIN, patient, contact))
    return n


# Eça Cleaner (linha de limpeza): duas diaristas, duas casas com rotina semanal de 2h e um cliente com login.
DIARISTAS = [
    {"name": "Lia Martins", "phone": "+5511900000005", "email": "lia" + DOMAIN, "category": "diarista",
     "hourly_rate_cents": 3000, "pix_key": "lia.pix" + DOMAIN, "pix_key_type": "EMAIL",
     "address": "Rua dos Pinheiros, 700, Pinheiros", "lat": -23.5668, "lng": -46.6862},
    {"name": "Joana Prado", "phone": "+5511900000006", "email": "joana" + DOMAIN, "category": "diarista",
     "hourly_rate_cents": 3000, "address": "Rua Joaquim Távora, 300, Vila Mariana", "lat": -23.5862, "lng": -46.6408},
]
CLEANING_HOMES = [
    {"patient": {"name": "Casa Marcos Lima", "service_line": "cleaning", "billing_visit_cents": 15000,
                 "address": "Rua Fradique Coutinho, 300, Pinheiros", "lat": -23.5600, "lng": -46.6870,
                 "notes": "Chave com o porteiro. Cachorro dócil (Tobias). Produtos na área de serviço."},
     "contact": {"name": "Marcos Lima", "phone": "+5511955550004", "relation": "morador", "is_responsible": True,
                 "is_payer": True, "cpf_cnpj": "29141777638"},
     "slots": [{"weekday": d, "start": "09:00", "duration_minutes": 120, "category": "diarista"} for d in (2, 5)],
     "tasks": [{"title": "Banheiros", "suggested_time": "09:00"}, {"title": "Cozinha e louça", "suggested_time": "09:40"},
               {"title": "Pó e aspirador nos quartos", "suggested_time": "10:20"},
               {"title": "Troca de roupa de cama", "suggested_time": "10:45", "required": False}]},
    {"patient": {"name": "Apto Helena Costa", "service_line": "cleaning", "billing_visit_cents": 13000,
                 "address": "Rua Pelotas, 150, Vila Mariana", "lat": -23.5880, "lng": -46.6385,
                 "notes": "Interfone 42. Não usar cloro no piso de madeira."},
     "contact": {"name": "Helena Costa", "phone": "+5511955550005", "relation": "moradora", "is_responsible": True,
                 "is_payer": True, "cpf_cnpj": "01152449303"},
     "slots": [{"weekday": d, "start": "14:00", "duration_minutes": 120, "category": "diarista"} for d in (1, 4)],
     "tasks": [{"title": "Banheiro", "suggested_time": "14:00"}, {"title": "Cozinha", "suggested_time": "14:40"},
               {"title": "Sala e varanda", "suggested_time": "15:20"}]},
]
DIARISTA_AVAIL = [(d, "08:00", "18:00") for d in range(1, 7)]


def apply_demo_cleaning(app, db, admin_id: int) -> str | None:
    """Cria a parte de limpeza da demonstração (Eça Cleaner) se ainda não existe. Roda também num banco que
    já tinha a demonstração do cuidado, então dá para ligar a limpeza no Heroku só rodando o seed de novo."""
    from homecare.payroll import create_pay_item
    if db.query("SELECT 1 FROM users WHERE email = %s", ("lia" + DOMAIN,)):
        return None
    agency_id = db.query("SELECT agency_id FROM users WHERE id = %s", (admin_id,))[0]["agency_id"]
    c = app.test_client()
    with c.session_transaction() as s:
        s["uid"] = admin_id

    def call(method: str, url: str, body: dict | None = None) -> dict:
        r = c.open("/api/v1" + url, method=method, json=body if body is not None else {})
        if r.status_code >= 400:
            raise SystemExit(f"{method} {url} -> {r.status_code} {r.get_json()}")
        return r.get_json()

    ids = {}
    for d in DIARISTAS:
        cid = call("POST", "/caregivers", d)["id"]
        ids[d["name"]] = cid
        call("PUT", f"/caregivers/{cid}/availability",
             {"windows": [{"weekday": w, "start": a, "end": b} for w, a, b in DIARISTA_AVAIL]})
    db.query("UPDATE users SET status = 'active' WHERE id = ANY(%s)", (list(ids.values()),))
    db.query("INSERT INTO consents (user_id, purpose, terms_version) SELECT unnest(%s::bigint[]), "
             "'contrato_e_privacidade', 'demo'", (list(ids.values()),))
    today = datetime.now(TZ).date()
    homes = []
    for home, who in zip(CLEANING_HOMES, ("Lia Martins", "Joana Prado")):
        pid = call("POST", "/patients", home["patient"])["id"]
        homes.append((pid, ids[who], home))
        call("POST", f"/patients/{pid}/contacts", home["contact"])
        slots = [{**sl, "preferred_caregiver_id": ids[who]} for sl in home["slots"]]
        call("POST", f"/patients/{pid}/care-plan", {"valid_from": today.isoformat(), "slots": slots, "tasks": home["tasks"]})
    # Cliente da limpeza com login (portal em amarelo): o Marcos vê a casa dele em /familia.
    marcos = CLEANING_HOMES[0]["contact"]
    uid = db.query("INSERT INTO users (agency_id, role, name, email, phone, status) VALUES (%s, 'family', %s, %s, %s, "
                   "'active') RETURNING id", (agency_id, marcos["name"], "cliente" + DOMAIN, marcos["phone"]))[0]["id"]
    db.query("UPDATE patient_contacts SET user_id = %s WHERE patient_id = %s AND name = %s", (uid, homes[0][0], marcos["name"]))
    db.query("INSERT INTO consents (user_id, purpose, terms_version) VALUES (%s, 'contrato_e_privacidade', 'demo')", (uid,))

    # Escala: a diarista preferida de cada casa; uma visita fica em aberto para a demonstração.
    filled = 0
    gaps = [g for g in c.get("/api/v1/schedule/gaps?days=21").get_json() if g["patient_id"] in {h[0] for h in homes}]
    for i, g in enumerate(gaps):
        if i == 3:
            continue
        cands = [x for x in c.get(f"/api/v1/shifts/{g['id']}/candidates").get_json() if x["eligible"]]
        if cands:
            filled += c.post(f"/api/v1/shifts/{g['id']}/assign", json={"caregiver_id": cands[0]["caregiver_id"],
                             "confirmed": True, "channel": "phone"}).status_code == 200
    # Histórico: visitas das duas últimas semanas, realizadas.
    history = 0
    with db.connection() as conn, conn.cursor() as cur:
        for back in range(14, 0, -1):
            day = today - timedelta(days=back)
            for pid, cid, home in homes:
                for sl in home["slots"]:
                    if sl["weekday"] != day.isoweekday():
                        continue
                    starts = datetime(day.year, day.month, day.day, int(sl["start"][:2]), tzinfo=TZ)
                    ends = starts + timedelta(minutes=sl["duration_minutes"])
                    cur.execute("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category, "
                                "caregiver_id, status) VALUES (%s, %s, %s, %s, 'diarista', %s, 'completed') RETURNING *",
                                (agency_id, pid, starts, ends, cid))
                    sh = cur.fetchone()
                    cur.execute("INSERT INTO attendances (shift_id, check_in_at, check_out_at, method) VALUES "
                                "(%s, %s, %s, 'whatsapp')", (sh["id"], starts + timedelta(minutes=2), ends - timedelta(minutes=4)))
                    cur.execute("INSERT INTO care_notes (shift_id, author_id, body, source) VALUES (%s, %s, %s, 'whatsapp')",
                                (sh["id"], cid, "Casa limpa. Faltando detergente na área de serviço."))
                    create_pay_item(cur, sh)
                    history += 1
    # Uma visita "agora" para a Lia testar check-in e tarefas pelo app ou pelo simulador.
    now = datetime.now(timezone.utc)
    starts = now + timedelta(minutes=10)
    sid = call("POST", "/shifts", {"patient_id": homes[0][0], "starts_at": starts.isoformat(),
                                   "ends_at": (starts + timedelta(hours=2)).isoformat(), "category": "diarista"})["id"]
    c.post(f"/api/v1/shifts/{sid}/assign", json={"caregiver_id": ids["Lia Martins"], "confirmed": True,
                                                 "channel": "phone", "force": True, "reason": "demonstração"})
    return (f"Limpeza: {len(ids)} diaristas, {len(homes)} casas, {filled} visitas escaladas, {history} no histórico, "
            "1 visita agora para a Lia. Contas: lia@, joana@ e cliente@homecare.test (Marcos).")


# Centrais separadas: um admin só da limpeza e um só do cuidado (o admin@ continua vendo as duas, como dono).
CENTRALS = [
    ("Paula, Central Cleaner (teste)", "central.limpeza" + DOMAIN, "cleaning", "+5511900000092"),
    ("Rafael, Central Home Care (teste)", "central.cuidado" + DOMAIN, "care", "+5511900000093"),
]


def apply_demo_centrals(db, agency_id: int) -> int:
    n = 0
    for name, email, line, phone in CENTRALS:
        if not db.query("SELECT 1 FROM users WHERE email = %s", (email,)):
            db.query("INSERT INTO users (agency_id, role, name, email, phone, status, service_line) "
                     "VALUES (%s, 'admin', %s, %s, %s, 'active', %s)", (agency_id, name, email, phone, line))
            n += 1
    return n


PHONE_ENV = {  # variável -> conta de teste que recebe o celular real
    "SEED_CAREGIVER_PHONE": ("users", "ana" + DOMAIN),
    "SEED_ADMIN_PHONE": ("users", "admin" + DOMAIN),
    "SEED_FAMILY_PHONE": ("users", "familia" + DOMAIN),  # a conta da família e o contato da Dona Maria
}


# Perfis prontos (entrevista já respondida) para o painel e a família terem o que mostrar. A Ana e a Lia
# ficam sem perfil de propósito: quem entra com elas vê a entrevista abrir sozinha.
DEMO_PROFILES = {
    "bruno" + DOMAIN: ({"experiencia": "3-5", "formacao": ["curso_cuidador", "primeiros_socorros"],
                        "especialidades": ["alzheimer", "cadeirante"], "cuidados": ["banho", "remedios", "passeio"],
                        "jeito": ["paciencia", "calma"], "idiomas": ["pt"], "extras": ["nao_fuma", "pernoite", "vacinas"]},
                       "Oi, eu sou Bruno. Trabalho cuidando de pessoas há 3 a 5 anos, com experiência em Alzheimer "
                       "e cadeira de rodas. Gosto de passeio e de manter a rotina dos remédios em dia."),
    "carla" + DOMAIN: ({"experiencia": "10+", "formacao": ["tecnico", "primeiros_socorros"],
                        "especialidades": ["acamado", "pos_operatorio", "sonda", "paliativo"],
                        "cuidados": ["remedios", "banho", "comida"], "jeito": ["carinho", "organizacao", "discricao"],
                        "idiomas": ["pt", "es"], "extras": ["nao_fuma", "vacinas", "referencias", "carro"]},
                       "Oi, eu sou Carla, técnica de enfermagem há mais de 10 anos. Cuido de pessoas acamadas e "
                       "em pós-operatório, com sonda e curativos. As famílias elogiam meu carinho e a organização."),
    "joana" + DOMAIN: ({"experiencia": "5-10", "servicos": ["dia_a_dia", "pesada", "passar", "organizar"],
                        "produtos": "casa", "jeito": ["capricho", "pontualidade", "discricao"], "idiomas": ["pt"],
                        "extras": ["nao_fuma", "pets", "referencias"]},
                       "Oi, eu sou Joana. Trabalho com limpeza há 5 a 10 anos. Faço do dia a dia à limpeza pesada, "
                       "passo roupa e organizo armários. Os clientes elogiam meu capricho e a pontualidade."),
}


# Perfil de idoso contado pela família (entrevista do app Eça Família). A Dona Lúcia fica sem, para a Rita
# (familia@) fazer a entrevista ao entrar; a Dona Maria já vem pronta, como exemplo no painel.
DEMO_ELDERS = {
    "Dona Maria Oliveira": ({"chamar": "Dona Maria", "mobilidade": "andador", "saude": ["pressao"],
                             "ajuda": ["banho", "remedios", "passeio"], "jeito": ["conversa", "alegre"],
                             "gostos": ["musica", "plantas", "fe"], "comida": ["sal"], "preferencia": "mulher"},
                            "Viúva, mãe da Carla e avó de três. Liga o rádio logo cedo e adora conversar "
                            "sobre as plantas da varanda. Usa andador e precisa de ajuda no banho."),
}


def apply_demo_profiles(db) -> int:
    """Preenche os perfis de exemplo que ainda estão vazios. Idempotente."""
    import json
    n = 0
    for email, (answers, bio) in DEMO_PROFILES.items():
        rows = db.query("UPDATE caregivers c SET profile = %s::jsonb, bio = %s, profile_done_at = now() FROM users u "
                        "WHERE u.id = c.user_id AND u.email = %s AND c.profile = '{}'::jsonb RETURNING c.user_id",
                        (json.dumps(answers), bio, email))
        n += len(rows)
    for name, (answers, about) in DEMO_ELDERS.items():
        n += len(db.query("UPDATE patients SET profile = %s::jsonb, about = %s, profile_done_at = now() "
                          "WHERE name = %s AND profile = '{}'::jsonb RETURNING id", (json.dumps(answers), about, name)))
    return n


def apply_demo_family_history(db) -> int:
    """Noites do Bruno com a Dona Lúcia nas duas últimas semanas (segunda, quarta e sexta, 22h às 6h), realizadas,
    com chegada, saída, recado e a medicação feita: é o que a Rita (familia@) vê no Hoje, na Equipe e no que vira
    fatura em Pagar. Só roda se a Dona Lúcia ainda não tem nenhum plantão realizado. Idempotente."""
    from homecare.payroll import create_pay_item
    rows = db.query("SELECT p.id, p.agency_id FROM patients p WHERE p.name = 'Dona Lúcia Fernandes' AND NOT EXISTS "
                    "(SELECT 1 FROM shifts s WHERE s.patient_id = p.id AND s.status IN ('completed', 'approved', 'paid'))")
    bruno = db.query("SELECT id FROM users WHERE email = %s", ("bruno" + DOMAIN,))
    if not rows or not bruno:
        return 0
    pid, agency_id, cid = rows[0]["id"], rows[0]["agency_id"], bruno[0]["id"]
    task = db.query("SELECT ct.id FROM care_tasks ct JOIN care_plans cp ON cp.id = ct.care_plan_id "
                    "WHERE cp.patient_id = %s ORDER BY ct.position, ct.id LIMIT 1", (pid,))
    notes = ["Noite tranquila. Tomou a medicação às 22h30 e dormiu bem.",
             "Acordou às 2h um pouco agitada; conversamos e ouvimos música. Voltou a dormir.",
             "Jantou bem e assistiu à novela antes de deitar. Noite sem intercorrências."]
    today = datetime.now(TZ).date()
    n = 0
    with db.connection() as conn, conn.cursor() as cur:
        for back in range(14, 0, -1):
            day = today - timedelta(days=back)
            if day.isoweekday() not in (1, 3, 5):
                continue
            starts = datetime(day.year, day.month, day.day, 22, tzinfo=TZ)
            ends = starts + timedelta(hours=8)
            if ends > datetime.now(TZ):
                continue
            cur.execute("SELECT 1 FROM shifts WHERE patient_id = %s AND status <> 'cancelled' AND starts_at < %s "
                        "AND ends_at > %s", (pid, ends, starts))
            if cur.fetchone():
                continue
            cur.execute("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category, caregiver_id, "
                        "status) VALUES (%s, %s, %s, %s, 'cuidador', %s, 'completed') RETURNING *",
                        (agency_id, pid, starts, ends, cid))
            sh = cur.fetchone()
            cur.execute("INSERT INTO attendances (shift_id, check_in_at, check_out_at, method) VALUES (%s, %s, %s, 'whatsapp')",
                        (sh["id"], starts - timedelta(minutes=4), ends + timedelta(minutes=2)))
            cur.execute("INSERT INTO care_notes (shift_id, author_id, body, source) VALUES (%s, %s, %s, 'whatsapp')",
                        (sh["id"], cid, notes[n % len(notes)]))
            if task:
                cur.execute("INSERT INTO task_completions (shift_id, task_id, done_at) VALUES (%s, %s, %s)",
                            (sh["id"], task[0]["id"], starts + timedelta(minutes=31)))
            create_pay_item(cur, sh)
            n += 1
    return n


def apply_demo_companion(db) -> str | None:
    """Companhia (fase 1): Ana e Carla topam visitas de companhia, e a Dona Lúcia ganha uma visita de companhia
    feita há 3 dias (Carla levou à consulta), ainda sem nota, para a Rita (familia@) avaliar. Roda uma vez:
    se já existe alguma visita de companhia, não mexe em nada (nem em quem desligou a companhia)."""
    from homecare.payroll import create_pay_item
    if db.query("SELECT 1 FROM shifts WHERE purpose IS NOT NULL LIMIT 1"):
        return None
    db.query("UPDATE caregivers c SET does_companion = true FROM users u WHERE u.id = c.user_id AND u.email = ANY(%s)",
             (["ana" + DOMAIN, "carla" + DOMAIN],))
    rows = db.query("SELECT id, agency_id FROM patients WHERE name = 'Dona Lúcia Fernandes'")
    carla = db.query("SELECT id FROM users WHERE email = %s", ("carla" + DOMAIN,))
    if not rows or not carla:
        return "Companhia: Ana e Carla fazem visitas de companhia."
    day = datetime.now(TZ).date() - timedelta(days=3)
    starts = datetime(day.year, day.month, day.day, 14, tzinfo=TZ)
    ends = starts + timedelta(hours=2)
    with db.connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM shifts WHERE caregiver_id = %s AND status <> 'cancelled' AND starts_at < %s AND ends_at > %s",
                    (carla[0]["id"], ends, starts))
        if cur.fetchone():
            return "Companhia: Ana e Carla fazem visitas de companhia."
        cur.execute("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category, caregiver_id, status, "
                    "purpose, family_note) VALUES (%s, %s, %s, %s, 'cuidador', %s, 'completed', 'consulta', %s) RETURNING *",
                    (rows[0]["agency_id"], rows[0]["id"], starts, ends, carla[0]["id"], "Cardiologista às 14h30, levar os exames"))
        sh = cur.fetchone()
        cur.execute("INSERT INTO attendances (shift_id, check_in_at, check_out_at, method) VALUES (%s, %s, %s, 'app')",
                    (sh["id"], starts - timedelta(minutes=5), ends + timedelta(minutes=3)))
        cur.execute("INSERT INTO care_notes (shift_id, author_id, body, source) VALUES (%s, %s, %s, 'app')",
                    (sh["id"], carla[0]["id"], "Consulta tranquila. O médico manteve os remédios; exames de volta na pasta."))
        create_pay_item(cur, sh)
    return "Companhia: Ana e Carla fazem companhia; 1 visita de companhia feita com a Dona Lúcia (para a Rita avaliar)."


def apply_demo_phones(db) -> list[str]:
    """Troca os telefones fictícios pelos reais das variáveis SEED_*_PHONE. Devolve o que mudou."""
    from homecare.http import normalize_phone
    changed = []
    for var, (table, key) in PHONE_ENV.items():
        raw = (os.getenv(var) or "").strip()
        if not raw:
            continue
        phone = normalize_phone(raw)
        if not phone:
            raise SystemExit(f"{var}: telefone inválido (use +55 DDD número)")
        if table == "users":
            other = db.query("SELECT email FROM users WHERE phone = %s AND email <> %s", (phone, key))
            if other:
                raise SystemExit(f"{var}: esse telefone já é de outra conta")
            db.query("UPDATE users SET phone = %s, phone_verified_at = now() WHERE email = %s", (phone, key))
            db.query("UPDATE patient_contacts pc SET phone = %s FROM users u WHERE u.id = pc.user_id AND u.email = %s",
                     (phone, key))
        changed.append(f"{var} -> {phone[:6]}…")
    return changed


def main() -> int:
    # No Heroku, a fase de release roda "seed.py --if-demo": só faz algo com DEMO_MODE=1 e é idempotente,
    # então a demonstração ganha as partes novas (como a limpeza) a cada publicação, sem ninguém rodar nada.
    if "--if-demo" in sys.argv and os.getenv("DEMO_MODE") != "1":
        return 0
    os.environ.pop("WA_TOKEN", None)  # o seed nunca manda WhatsApp de verdade
    from heroku_app import get_db
    from homecare import create_app
    from homecare.payroll import create_pay_item

    app = create_app()
    with app.app_context():
        db = get_db()
        if db.query("SELECT 1 FROM users WHERE email LIKE %s LIMIT 1", ("%" + DOMAIN,)):
            changed = apply_demo_phones(db)
            billed = apply_demo_billing(db)
            admin = db.query("SELECT id FROM users WHERE email = %s", ("admin" + DOMAIN,))
            cleaning = apply_demo_cleaning(app, db, admin[0]["id"]) if admin else None
            profiles = apply_demo_profiles(db)
            nights = apply_demo_family_history(db)
            ag = db.query("SELECT agency_id FROM users WHERE email = %s", ("admin" + DOMAIN,))
            centrals = apply_demo_centrals(db, ag[0]["agency_id"]) if ag else 0
            companion = apply_demo_companion(db)
            db.close()
            if companion:
                print(companion)
            if nights:
                print(f"Noites realizadas com a Dona Lúcia (demo da família): {nights}.")
            if profiles:
                print(f"Perfis de exemplo preenchidos: {profiles}.")
            if cleaning:
                print(cleaning)
            if centrals:
                print("Centrais separadas: central.limpeza@ e central.cuidado@homecare.test.")
            if changed:
                print("Telefones da demonstração atualizados: " + ", ".join(changed))
            if billed:
                print(f"Valor por hora e pagador definidos em {billed} idosos da demonstração.")
            if not changed and not billed and not cleaning and not profiles and not nights and not centrals and not companion:
                print("Já existem contas de teste (@homecare.test). Nada a fazer.")
            return 0
        agency = db.query("SELECT id FROM agencies ORDER BY id LIMIT 1")
        agency_id = agency[0]["id"] if agency else db.query(
            "INSERT INTO agencies (name) VALUES (%s) RETURNING id", (os.getenv("AGENCY_NAME", "Home Care Demo"),))[0]["id"]
        admin_id = db.query("INSERT INTO users (agency_id, role, name, email, phone, status) VALUES (%s, 'admin', "
                            "'Admin (teste)', %s, '+5511900000090', 'active') RETURNING id",
                            (agency_id, "admin" + DOMAIN))[0]["id"]
        db.query("INSERT INTO users (agency_id, role, name, email, phone, status) VALUES (%s, 'coordinator', "
                 "'Coordenação (teste)', %s, '+5511900000091', 'active')", (agency_id, "coordenacao" + DOMAIN))
        real = (os.getenv("SEED_ADMIN_EMAIL") or "").strip().lower()
        if real and not db.query("SELECT 1 FROM users WHERE email = %s", (real,)):
            db.query("INSERT INTO users (agency_id, role, name, email) VALUES (%s, 'admin', %s, %s)",
                     (agency_id, real.split("@")[0], real))

        c = app.test_client()
        with c.session_transaction() as s:
            s["uid"] = admin_id

        def call(method: str, url: str, body: dict | None = None) -> dict:
            r = c.open("/api/v1" + url, method=method, json=body if body is not None else {})
            if r.status_code >= 400:
                raise SystemExit(f"{method} {url} -> {r.status_code} {r.get_json()}")
            return r.get_json()

        cg_ids = {}
        for cg in CAREGIVERS:
            cid = call("POST", "/caregivers", cg)["id"]
            cg_ids[cg["name"]] = cid
            call("PUT", f"/caregivers/{cid}/availability",
                 {"windows": [{"weekday": d, "start": a, "end": b} for d, a, b in AVAIL[cg["name"]]]})
        db.query("UPDATE users SET status = 'active' WHERE id = ANY(%s)", (list(cg_ids.values()),))
        db.query("INSERT INTO consents (user_id, purpose, terms_version) SELECT unnest(%s::bigint[]), "
                 "'contrato_e_privacidade', 'demo'", (list(cg_ids.values()),))

        today = datetime.now(TZ).date()
        pids = []
        for p in PATIENTS:
            pid = call("POST", "/patients", p["patient"])["id"]
            pids.append(pid)
            call("POST", f"/patients/{pid}/contacts", p["contact"])
            call("POST", f"/patients/{pid}/care-plan", {"valid_from": today.isoformat(),
                                                         "slots": p["slots"], "tasks": p["tasks"]})
        db.query("UPDATE patient_contacts SET consent_at = now() WHERE receives_daily_summary")
        # Conta da família (Eça Família): a sobrinha da Dona Lúcia vê o dia dela em /familia. É a Dona Lúcia que
        # recebe o plantão "agora" da Ana, então o check-in da Ana acende a luz na tela da família.
        fam = PATIENTS[2]["contact"]
        fam_id = db.query("INSERT INTO users (agency_id, role, name, email, phone, status) VALUES (%s, 'family', %s, %s, %s, "
                          "'active') RETURNING id", (agency_id, "Rita Fernandes", "familia" + DOMAIN, fam["phone"]))[0]["id"]
        db.query("UPDATE patient_contacts SET user_id = %s WHERE patient_id = %s AND name = %s", (fam_id, pids[2], fam["name"]))
        db.query("INSERT INTO consents (user_id, purpose, terms_version) VALUES (%s, 'contrato_e_privacidade', 'demo')", (fam_id,))

        # Escala das próximas 3 semanas: candidato mais bem colocado; alguns ficam como convocação ou buraco.
        gaps = c.get("/api/v1/schedule/gaps?days=21").get_json()
        filled = 0
        for i, g in enumerate(gaps):
            if i % 9 == 4:
                continue  # deixa buracos para a demonstração
            cands = [x for x in c.get(f"/api/v1/shifts/{g['id']}/candidates").get_json() if x["eligible"]]
            if not cands:
                continue
            confirmed = i % 7 != 3  # alguns ficam como convocação pendente
            r = c.post(f"/api/v1/shifts/{g['id']}/assign", json={"caregiver_id": cands[0]["caregiver_id"],
                                                                  "confirmed": confirmed, "channel": "phone" if confirmed else "whatsapp"})
            filled += r.status_code == 200

        # Histórico: plantões das duas últimas semanas, realizados e com valores (alguns aprovados, alguns pagos).
        now = datetime.now(timezone.utc)
        with db.connection() as conn, conn.cursor() as cur:
            history = 0
            for back in range(14, 0, -1):
                for pid, who, start_h, hours in ((pids[0], "Ana Souza", 7, 8), (pids[1], "Carla Dias", 8, 4),
                                                 (pids[2], "Bruno Lima", 22, 8)):
                    day = today - timedelta(days=back)
                    if pid == pids[1] and day.isoweekday() > 5:
                        continue
                    if pid == pids[2] and day.isoweekday() not in (1, 3, 5):
                        continue
                    starts = datetime(day.year, day.month, day.day, start_h, tzinfo=TZ)
                    ends = starts + timedelta(hours=hours)
                    cid = cg_ids[who]
                    cat = "tecnico_enfermagem" if who == "Carla Dias" else "cuidador"
                    cur.execute("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category, "
                                "caregiver_id, status) VALUES (%s, %s, %s, %s, %s, %s, 'completed') RETURNING *",
                                (agency_id, pid, starts, ends, cat, cid))
                    sh = cur.fetchone()
                    cur.execute("INSERT INTO attendances (shift_id, check_in_at, check_out_at, method) VALUES "
                                "(%s, %s, %s, 'whatsapp')", (sh["id"], starts + timedelta(minutes=3), ends + timedelta(minutes=5)))
                    cur.execute("INSERT INTO care_notes (shift_id, author_id, body, source) VALUES (%s, %s, %s, 'whatsapp')",
                                (sh["id"], cid, "Plantão tranquilo. Alimentou-se bem e tomou a medicação no horário."))
                    create_pay_item(cur, sh)
                    history += 1
        # Aprova os mais antigos (a última semana fica para aprovar na demonstração).
        old = db.query("SELECT pi.id FROM pay_items pi JOIN shifts sh ON sh.id = pi.shift_id "
                       "WHERE sh.starts_at < %s", (now - timedelta(days=7),))
        if old:
            call("POST", "/pay-items/approve", {"ids": [r["id"] for r in old]})

        # Um plantão "agora" para a Ana testar check-in, tarefas e check-out no app ou no simulador.
        starts = now + timedelta(minutes=10)
        sid = call("POST", "/shifts", {"patient_id": pids[2], "starts_at": starts.isoformat(),
                                       "ends_at": (starts + timedelta(hours=6)).isoformat(), "category": "cuidador"})["id"]
        r = c.post(f"/api/v1/shifts/{sid}/assign", json={"caregiver_id": cg_ids["Ana Souza"], "confirmed": True,
                                                         "channel": "phone", "force": True, "reason": "demonstração"})
        now_ok = r.status_code == 200
        changed = apply_demo_phones(db)
        apply_demo_billing(db)
        cleaning = apply_demo_cleaning(app, db, admin_id)
        apply_demo_centrals(db, agency_id)
        apply_demo_profiles(db)
        apply_demo_companion(db)

        db.close()
    print(f"Pronto: {len(cg_ids)} profissionais, {len(pids)} idosos, {filled} plantões escalados, "
          f"{history} plantões no histórico" + (", 1 plantão agora para a Ana" if now_ok else "") + ".")
    print("Contas de teste: admin@homecare.test, coordenacao@homecare.test, ana@, bruno@, carla@, diego@homecare.test "
          "e familia@homecare.test (sobrinha da Dona Lúcia).")
    if cleaning:
        print(cleaning)
    print("Centrais separadas: central.limpeza@ e central.cuidado@homecare.test (admin@ vê as duas).")
    print("Com DEMO_MODE=1, entre por /entrar sem senha. Sem DEMO_MODE, use o código por WhatsApp (simulado).")
    if changed:
        print("Telefones reais da demonstração: " + ", ".join(changed))
    return 0


if __name__ == "__main__":
    if "--if-demo" in sys.argv:
        # Na release, um problema na demonstração nunca pode travar a publicação do app.
        try:
            main()
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            print(f"seed da demonstração não rodou: {exc}")
        sys.exit(0)
    sys.exit(main())
