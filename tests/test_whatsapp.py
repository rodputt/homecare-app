"""Fase 2: convites, login por código, bot do WhatsApp, execução do plantão e rotinas do worker."""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest

from tests.test_api import make_caregiver, make_patient, plan_every_day

ANA = "+5511988880001"
ADMIN_PHONE = "+5511977770000"


def now():
    return datetime.now(timezone.utc)


def sim(api, phone, **msg):
    r = api.post("/whatsapp/simulate", {"phone": phone, **msg})
    assert r.status_code == 200, r.json
    return [x["preview"] for x in r.json["replies"]]


@pytest.fixture()
def team(api, db, agency):
    """Admin com celular, uma cuidadora ativa (R$ 25/h, intermitente) e um idoso."""
    db.query("UPDATE users SET phone = %s WHERE id = %s", (ADMIN_PHONE, agency["admin_id"]))
    ana = make_caregiver(api, "Ana Souza", ANA, hourly_rate_cents=2500)
    db.query("UPDATE users SET status = 'active' WHERE id = %s", (ana,))
    pid = make_patient(api, "Dona Maria", address="Rua A, 10, Pinheiros")
    return {"ana": ana, "pid": pid}


def extra_shift(api, pid, start_in: timedelta, hours=4):
    starts = now() + start_in
    r = api.post("/shifts", {"patient_id": pid, "starts_at": starts.isoformat(),
                             "ends_at": (starts + timedelta(hours=hours)).isoformat(), "category": "cuidador"})
    assert r.status_code == 201, r.json
    return r.json["id"]


def outbox(db, **where):
    sql = "SELECT * FROM wa_outbox"
    if where:
        sql += " WHERE " + " AND ".join(f"{k} = %s" for k in where)
    return db.query(sql + " ORDER BY id", tuple(where.values()))


# ------------------------------------------------------------------------------------------ pagamento

def test_intermittent_pay_breakdown():
    from homecare.payroll import brl, compute
    b = compute(240, 2500, "clt_intermitente")
    assert (b.base_cents, b.vacation_cents, b.vacation_bonus_cents, b.thirteenth_cents, b.dsr_cents) == \
        (10000, 833, 278, 833, 1667)
    assert b.total_cents == 13611 and brl(b.total_cents) == "R$ 136,11"
    assert compute(240, 2500, "autonomo").total_cents == 10000
    assert brl(123456789) == "R$ 1.234.567,89"


# ------------------------------------------------------------------------------------------ convite e login

def test_invite_by_link_activates_and_records_consent(api, app, db, agency):
    cid = make_caregiver(api, "Bia Lima", "+5511988880002", email="bia@example.com")
    r = api.post(f"/users/{cid}/invite")
    assert r.status_code == 201 and r.json["sent"] == ["whatsapp", "email"]
    token = r.json["link"].rsplit("/", 1)[1]
    assert app.config["MAIL_OUTBOX"][-1]["to"] == "bia@example.com"
    assert outbox(db, kind="invite")[0]["params"]["link"] == r.json["link"]

    anon = app.test_client()
    info = anon.get(f"/auth/invite/{token}")
    assert info.status_code == 200 and info.json["name"] == "Bia Lima"
    assert anon.post(f"/auth/invite/{token}/accept", json={}).status_code == 422
    r = anon.post(f"/auth/invite/{token}/accept", json={"accept_terms": True})
    assert r.status_code == 200 and r.json["user"]["status"] == "active"
    assert anon.get("/api/v1/me").json["id"] == cid
    assert db.query("SELECT terms_version FROM consents WHERE user_id = %s", (cid,))[0]["terms_version"]
    assert anon.get(f"/auth/invite/{token}").status_code == 404  # uso único


def test_invite_accepted_on_whatsapp(api, db):
    cid = make_caregiver(api, "Bia Lima", "+5511988880002")
    api.post(f"/users/{cid}/invite")
    replies = sim(api, "+5511988880002", text="oi")
    assert "aceite o contrato" in replies[0]
    replies = sim(api, "+5511988880002", button="terms:accept")
    assert "conta está ativa" in replies[0]
    assert db.query("SELECT status FROM users WHERE id = %s", (cid,))[0]["status"] == "active"


def test_login_code_by_email_and_whatsapp(app, api, db, team):
    db.query("UPDATE users SET email = 'ana@cuida.com' WHERE id = %s", (team["ana"],))
    c = app.test_client()
    generic = c.post("/auth/code/request", json={"destination": "ninguem@example.com"})
    assert generic.status_code == 200
    r = c.post("/auth/code/request", json={"destination": "ANA@cuida.com"})
    assert r.json["message"] == generic.json["message"]  # não revela se a conta existe
    code = app.config["MAIL_OUTBOX"][-1]["subject"].rsplit(" ", 1)[1]
    wrong = "000000" if code != "000000" else "111111"
    assert c.post("/auth/code/verify", json={"destination": "ana@cuida.com", "code": wrong}).status_code == 401
    r = c.post("/auth/code/verify", json={"destination": "ana@cuida.com", "code": code})
    assert r.status_code == 200 and c.get("/api/v1/me").json["role"] == "caregiver"
    assert c.post("/auth/code/verify", json={"destination": "ana@cuida.com", "code": code}).status_code == 401

    c2 = app.test_client()
    c2.post("/auth/code/request", json={"destination": "(11) 98888-0001"})
    code = outbox(db, kind="login_code")[-1]["params"]["code"]
    assert c2.post("/auth/code/verify", json={"destination": ANA, "code": code}).status_code == 200
    # o painel nunca mostra o código
    assert all(m["params"]["code"] == "••••••" for m in api.get("/whatsapp/outbox").json if m["kind"] == "login_code")


def test_login_code_rate_limit_and_attempts(app, team, db):
    c = app.test_client()
    for _ in range(4):
        c.post("/auth/code/request", json={"destination": ANA})
    assert len(outbox(db, kind="login_code")) == 3
    for _ in range(5):
        c.post("/auth/code/verify", json={"destination": ANA, "code": "999999"})
    code = outbox(db, kind="login_code")[-1]["params"]["code"]
    assert c.post("/auth/code/verify", json={"destination": ANA, "code": code}).status_code == 401


# ------------------------------------------------------------------------------------------ bot

def test_offer_sent_and_accepted_on_whatsapp(api, db, team):
    plan_every_day(api, team["pid"])
    gap = api.get("/schedule/gaps?days=30").json[0]
    api.post(f"/shifts/{gap['id']}/assign", {"caregiver_id": team["ana"]})
    offer = outbox(db, kind="offer")
    assert len(offer) == 1 and offer[0]["params"]["patient"] == "Dona Maria" and offer[0]["params"]["area"] == "Pinheiros"
    replies = sim(api, ANA, button=f"offer:accept:{offer[0]['offer_id']}")
    assert replies[0].startswith("Plantão confirmado")
    assert api.get(f"/shifts/{gap['id']}").json["status"] == "confirmed"
    assert "já foi aceita" in sim(api, ANA, button=f"offer:accept:{offer[0]['offer_id']}")[0]
    if gap["starts_at"] < (now() + timedelta(days=7)).isoformat():
        assert "Seus próximos plantões" in sim(api, ANA, text="Agenda")[0]


def test_shift_on_whatsapp_end_to_end(api, db, team):
    sid = extra_shift(api, team["pid"], timedelta(minutes=10))
    assert api.post(f"/shifts/{sid}/assign", {"caregiver_id": team["ana"], "confirmed": True}).status_code == 200
    assert "Check-in às" in sim(api, ANA, text="cheguei")[0]
    assert sim(api, ANA, lat=-23.56, lng=-46.69) == ["Localização registrada no plantão."]
    assert "Pode escrever" in sim(api, ANA, text="Nota")[0]
    assert "Nota registrada" in sim(api, ANA, text="Almoçou bem e tomou os remédios")[0]
    replies = sim(api, ANA, text="Ocorrência URGENTE: tropeçou, sem ferimentos")
    assert "SAMU" in replies[0]
    alert = [m for m in outbox(db, kind="staff_alert") if "Ocorrência (ALTA)" in m["params"]["text"]]
    assert alert and alert[0]["phone"] == ADMIN_PHONE
    assert "Check-out às" in sim(api, ANA, text="Saí")[0]

    rec = api.get(f"/shifts/{sid}/record").json
    assert rec["shift"]["status"] == "completed" and rec["attendance"]["method"] == "whatsapp"
    assert rec["attendance"]["check_in_lat"] == -23.56
    assert [n["body"] for n in rec["notes"]] == ["Almoçou bem e tomou os remédios"]
    assert rec["incidents"][0]["severity"] == "high"
    item = db.query("SELECT * FROM pay_items WHERE shift_id = %s", (sid,))
    assert len(item) == 1 and item[0]["total_cents"] == 13611
    assert "a aprovar: 1 plantões, R$ 136,11" in sim(api, ANA, text="extrato")[0]


def test_cantgo_releases_and_alerts(api, db, team):
    sid = extra_shift(api, team["pid"], timedelta(days=4))
    api.post(f"/shifts/{sid}/assign", {"caregiver_id": team["ana"], "confirmed": True})
    assert "Avisamos a coordenação" in sim(api, ANA, button=f"cantgo:{sid}")[0]
    assert api.get(f"/shifts/{sid}").json["status"] == "open"
    assert any("não vai ao plantão" in m["params"]["text"] for m in outbox(db, kind="staff_alert"))


def test_unknown_number_and_family(api, db, team):
    assert "não está cadastrado" in sim(api, "+5511900000000", text="oi")[0]
    assert sim(api, "+5511900000000", text="oi de novo") == []  # uma orientação por dia
    api.post(f"/patients/{team['pid']}/contacts", {"name": "Carla (filha)", "phone": "+5511955550000"})
    assert "coordenação vai responder" in sim(api, "+5511955550000", text="Como ela está?")[0]
    assert any("Carla (filha)" in m["params"]["text"] for m in outbox(db, kind="staff_alert"))


def test_caregiver_app_flow(api, db, team):
    plan = plan_every_day(api, team["pid"])
    slot_id = db.query("SELECT id FROM care_plan_slots LIMIT 1")[0]["id"]
    starts = now() + timedelta(minutes=5)
    sid = db.query("INSERT INTO shifts (agency_id, patient_id, slot_id, seq, starts_at, ends_at, required_category, "
                   "caregiver_id, status) SELECT agency_id, patient_id, %s, 9, %s, %s, 'cuidador', %s, 'confirmed' "
                   "FROM shifts LIMIT 1 RETURNING id", (slot_id, starts, starts + timedelta(hours=4), team["ana"]))[0]["id"]
    assert plan
    api.login(team["ana"])
    today = api.get("/my/today").json
    assert today["current"]["id"] == sid and today["current"]["tasks"][0]["title"] == "Medicação oral"
    task = today["current"]["tasks"][0]["id"]
    assert api.post(f"/shifts/{sid}/tasks/{task}/done").status_code == 409  # antes do check-in
    assert api.post(f"/shifts/{sid}/check-in", {"lat": -23.5, "lng": -46.6}).json["status"] == "in_progress"
    assert api.post(f"/shifts/{sid}/tasks/{task}/done").json[0]["done_at"]
    assert api.post(f"/shifts/{sid}/notes", {"body": "Tudo tranquilo"}).status_code == 201
    r = api.c.post(f"/api/v1/shifts/{sid}/notes", data={"body": "foto", "photo": (_png(), "x.png")},
                   content_type="multipart/form-data", headers={"Origin": "http://localhost"})
    assert r.status_code == 201 and r.json["has_photo"]
    assert api.c.get(f"/api/v1/notes/{r.json['id']}/photo").status_code == 302
    # foto do tamanho que um celular tira (mais de 1 MB) passa; acima do limite, recusa com explicação
    for side, status in ((1000, 201), (2200, 413)):
        photo = _png(side)
        assert len(photo.getvalue()) > 2_000_000
        r = api.c.post(f"/api/v1/shifts/{sid}/notes", data={"photo": (photo, "x.png")},
                       content_type="multipart/form-data", headers={"Origin": "http://localhost"})
        assert r.status_code == status, r.json
    assert "10 MB" in r.json["error"]
    assert api.post(f"/shifts/{sid}/check-out").json["status"] == "completed"
    # check-in com horário só pela coordenação
    assert api.post(f"/shifts/{sid}/check-in", {"at": now().isoformat(), "reason": "x"}).status_code in (403, 409)


def _png(side=8):
    import io
    import os

    from PIL import Image
    buf = io.BytesIO()
    Image.frombytes("RGB", (side, side), os.urandom(side * side * 3)).save(buf, "PNG")  # ruído não comprime
    buf.seek(0)
    return buf


# ------------------------------------------------------------------------------------------ worker

def test_worker_reminders_missing_checkin_and_gaps(api, app, db, team):
    import worker
    from homecare.whatsapp import SimulatedTransport
    soon = extra_shift(api, team["pid"], timedelta(hours=1))
    api.post(f"/shifts/{soon}/assign", {"caregiver_id": team["ana"], "confirmed": True})
    late = extra_shift(api, team["pid"], timedelta(minutes=-40), hours=1)
    db.query("UPDATE shifts SET caregiver_id = %s, status = 'confirmed' WHERE id = %s", (team["ana"], late))
    missed = extra_shift(api, team["pid"], timedelta(hours=-6), hours=1)
    db.query("UPDATE shifts SET caregiver_id = %s, status = 'confirmed' WHERE id = %s", (team["ana"], missed))
    gap = extra_shift(api, team["pid"], timedelta(hours=5), hours=1)

    tr = SimulatedTransport()
    with app.app_context():
        s1 = worker.run_once(tr=tr)
        s2 = worker.run_once(tr=tr)
    assert s1["reminders"] == 1 and s2["reminders"] == 0
    assert outbox(db, dedupe_key=f"reminder2h:{soon}")
    assert outbox(db, dedupe_key=f"nocheckin:{late}") and outbox(db, dedupe_key=f"nocheckin-staff:{late}:u1")
    assert outbox(db, dedupe_key=f"gap6h:{gap}:u1")
    assert api.get(f"/shifts/{missed}").json["status"] == "no_show"
    assert not outbox(db, status="pending")  # tudo despachado (simulado)
    assert len(tr.sent) == len(outbox(db))


def test_family_summary(api, app, db, team):
    from homecare import jobs
    from homecare.shifts import agency_tz
    api.post(f"/patients/{team['pid']}/contacts", {"name": "Carla", "phone": "+5511955550000"})
    db.query("UPDATE patient_contacts SET receives_daily_summary = true, consent_at = now()")
    sid = extra_shift(api, team["pid"], timedelta(minutes=-30), hours=1)
    db.query("UPDATE shifts SET caregiver_id = %s, status = 'completed' WHERE id = %s", (team["ana"], sid))
    with app.app_context():
        from heroku_app import get_db
        with get_db().connection() as conn, conn.cursor() as cur:
            tz = agency_tz(cur, 1)
            late_evening = datetime.now(tz).replace(hour=21)
            n = jobs.family_summaries(cur, 1, tz, late_evening)
            again = jobs.family_summaries(cur, 1, tz, late_evening)
            early = jobs.family_summaries(cur, 1, tz, late_evening.replace(hour=9))
    # o plantão de teste pode cair no dia anterior se o teste rodar logo depois da meia-noite
    assert n in (0, 1) and again == 0 and early == 0


# ------------------------------------------------------------------------------------------ webhook

def test_webhook_signature_and_storage(app, db, team):
    app.config.update(WA_SECRET="s3cret", WA_PHONE_ID="123", WA_ALLOWED_PEERS="5511988880001")
    payload = {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "metadata": {"phone_number_id": "123"},
        "messages": [{"from": "5511988880001", "id": "wamid.1", "timestamp": str(int(now().timestamp())),
                      "type": "text", "text": {"body": "agenda"}},
                     {"from": "5511900000009", "id": "wamid.2", "timestamp": "1", "type": "text",
                      "text": {"body": "fora do piloto"}}]}}]}]}
    raw = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(b"s3cret", raw, hashlib.sha256).hexdigest()
    c = app.test_client()
    assert c.post("/webhooks/whatsapp", data=raw, content_type="application/json").status_code == 403
    for _ in range(2):
        r = c.post("/webhooks/whatsapp", data=raw, content_type="application/json",
                   headers={"X-Hub-Signature-256": sig})
        assert r.status_code == 200
    rows = db.query("SELECT phone, message FROM wa_inbox")
    assert len(rows) == 1 and rows[0]["phone"] == ANA and rows[0]["message"]["text"] == "agenda"
    assert db.query("SELECT wa_last_inbound_at FROM users WHERE phone = %s", (ANA,))[0]["wa_last_inbound_at"]
    app.config["WA_VERIFY_TOKEN"] = "v"
    ok = c.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=v&hub.challenge=42")
    assert ok.status_code == 200 and ok.data == b"42"
    assert c.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=x&hub.challenge=42").status_code == 403


def test_webhook_status_keeps_delivery_error(app, db, team):
    app.config.update(WA_PHONE_ID="123", WA_ALLOWED_PEERS="5511988880001")
    db.query("INSERT INTO wa_outbox (phone, kind, status, meta_id) VALUES (%s, 'login_code', 'sent', 'wamid.x') "
             "RETURNING id", (ANA,))
    from homecare.whatsapp import store_webhook
    with app.app_context():
        store_webhook({"entry": [{"changes": [{"field": "messages", "value": {
            "metadata": {"phone_number_id": "123"},
            "statuses": [{"id": "wamid.x", "status": "failed", "errors": [
                {"code": 131042, "title": "Business eligibility payment issue",
                 "error_data": {"details": "Message failed to send because there were one or more errors related "
                                           "to your payment method."}}]}]}}]}]})
    row = db.query("SELECT delivery, last_error FROM wa_outbox WHERE meta_id = 'wamid.x'")[0]
    assert row["delivery"] == "failed" and row["last_error"].startswith("Meta 131042: Message failed")


def test_simulator_refused_when_whatsapp_configured(api, app, team):
    app.config.update(WA_TOKEN="t", WA_PHONE_ID="1")
    assert api.post("/whatsapp/simulate", {"phone": ANA, "text": "oi"}).status_code == 409


def test_br_mobile_without_nine():
    from homecare.whatsapp import br_mobile
    assert br_mobile("551199488847") == "5511999488847"
    assert br_mobile("5511999488847") == "5511999488847"
    assert br_mobile("551132165400") == "551132165400"  # fixo fica como está
    assert br_mobile("16282354138") == "16282354138"


def test_queue_wakes_worker_right_away(app, db, team):
    """Código de login e mensagens recebidas acordam o worker por LISTEN/NOTIFY, sem esperar o ciclo de 30 s."""
    import worker
    c = app.test_client()
    with app.app_context():
        waker = worker.Waker()
        assert waker.wait(0.1) is False  # conecta e escuta; nada na fila
        assert c.post("/auth/code/request", json={"destination": ANA}).status_code == 200
        assert waker.wait(2) is True
        assert worker.run_messages()["outbox"]["simulated"] >= 1
        assert waker.wait(0.2) is False
        waker.conn.close()
