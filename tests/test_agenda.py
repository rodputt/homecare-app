"""A família cuida da agenda: rotina da semana, plantão extra, cancelamento e a Dona Claudia escalando sozinha."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from tests.test_api import make_caregiver, make_patient, plan_every_day
from tests.test_familia import _family
from tests.test_whatsapp import outbox

TZ = ZoneInfo("America/Sao_Paulo")


def _setup(api, db):
    pid = make_patient(api, "Dona Lúcia", billing_hourly_cents=3000)
    ana = make_caregiver(api, "Ana Souza", "+5511900000001", lat=-23.55, lng=-46.63)
    bia = make_caregiver(api, "Bia Lima", "+5511900000002", lat=-23.60, lng=-46.70)
    db.query("UPDATE users SET status = 'active' WHERE id IN (%s, %s)", (ana, bia))
    fam = _family(db, pid)
    return pid, ana, bia, fam


def _day(days):
    return (datetime.now(TZ) + timedelta(days=days)).date()


def test_extra_shift_invites_closest_and_rules(api, db):
    pid, ana, bia, fam = _setup(api, db)
    api.login(fam)
    r = api.post(f"/family/patients/{pid}/shifts", {"date": _day(5).isoformat(), "start": "08:00", "minutes": 360,
                                                     "note": "Vou viajar"})
    assert r.status_code == 201, r.json
    assert r.json["status"] == "offered" and r.json["kind"] == "extra" and r.json["caregiver"] is None
    row = db.query("SELECT caregiver_id, requested_by, required_category FROM shifts WHERE id = %s", (r.json["id"],))[0]
    assert row == {"caregiver_id": ana, "requested_by": fam, "required_category": "cuidador"}  # Ana é a mais perto
    assert outbox(db, kind="offer")
    # Ana recusa: a Dona Claudia chama a próxima (Bia) sem a central.
    api.login(ana)
    assert api.post(f"/shifts/{r.json['id']}/response", {"accepted": False}).status_code in (200, 201)
    from homecare import agenda
    with db.connection() as conn, conn.cursor() as cur:
        assert agenda.autofill(cur, db.query("SELECT agency_id FROM patients WHERE id = %s", (pid,))[0]["agency_id"],
                               datetime.now(TZ)) == 1
    assert db.query("SELECT caregiver_id, status FROM shifts WHERE id = %s", (r.json["id"],))[0] == \
        {"caregiver_id": bia, "status": "offered"}
    api.login(fam)
    bad = [({"date": _day(0).isoformat(), "start": "23:00", "minutes": 120}, "24 horas"),
           ({"date": _day(40).isoformat(), "start": "08:00", "minutes": 120}, "30 dias"),
           ({"date": _day(5).isoformat(), "start": "08:00", "minutes": 90}, "duração"),
           ({"date": _day(5).isoformat(), "start": "10:00", "minutes": 120}, "nesse horário")]
    for b, err in bad:
        r = api.post(f"/family/patients/{pid}/shifts", b)
        assert r.status_code in (409, 422) and err in r.json["error"], (b, r.json)


def test_cancel_needs_48h_and_warns_caregiver(api, db):
    pid, ana, bia, fam = _setup(api, db)
    api.login(fam)
    far = api.post(f"/family/patients/{pid}/shifts", {"date": _day(6).isoformat(), "start": "08:00", "minutes": 240}).json
    api.login(ana)
    api.post(f"/shifts/{far['id']}/response", {"accepted": True})
    api.login(fam)
    assert api.post(f"/family/shifts/{far['id']}/cancel").status_code == 200
    assert db.query("SELECT status, cancel_reason FROM shifts WHERE id = %s", (far["id"],))[0] == \
        {"status": "cancelled", "cancel_reason": "cancelado pela família"}
    assert "cancelou o plantão" in outbox(db, kind="text")[-1]["params"]["text"]
    # Em cima da hora: só a central.
    near = db.query("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category) "
                    "SELECT agency_id, id, now() + interval '30 hours', now() + interval '34 hours', 'cuidador' "
                    "FROM patients WHERE id = %s RETURNING id", (pid,))[0]["id"]
    r = api.post(f"/family/shifts/{near}/cancel")
    assert r.status_code == 409 and "48 horas" in r.json["error"]
    lst = api.get("/family/agenda").json["patients"][0]["shifts"]
    s = next(x for x in lst if x["id"] == near)
    assert s["can_cancel"] is False and s["central"] is False and s["kind"] == "extra" and s["by_family"] is False


def test_routine_change_keeps_same_people_and_invites_new(api, db):
    pid, ana, bia, fam = _setup(api, db)
    plan_every_day(api, pid, start="08:00", minutes=240)  # a central montou: todo dia 08:00-12:00
    # Ana já aceitou todos os plantões.
    for s in db.query("SELECT id FROM shifts WHERE patient_id = %s AND status = 'open'", (pid,)):
        api.post(f"/shifts/{s['id']}/assign", {"caregiver_id": ana, "confirmed": True})
    api.login(fam)
    ag = api.get("/family/agenda").json["patients"][0]
    assert ag["enabled"] and len(ag["routine"]["slots"]) == 7 and not ag["routine"]["by_family"]
    assert [t["name"] for t in ag["team"]] == ["Ana Souza"]
    first = ag["routine"]["first_change_day"]
    # Nova rotina: seg a sex 08:00-12:00 (igual), sábado vira 14:00-18:00, domingo sai.
    slots = [{"weekday": d, "start": "08:00", "duration_minutes": 240, "preferred_caregiver_id": ana} for d in range(1, 6)]
    slots.append({"weekday": 6, "start": "14:00", "duration_minutes": 240})
    too_soon = api.put(f"/family/patients/{pid}/routine", {"valid_from": _day(1).isoformat(), "slots": slots})
    assert too_soon.status_code == 422 and "3 dias" in too_soon.json["error"]
    r = api.put(f"/family/patients/{pid}/routine", {"valid_from": first, "slots": slots})
    assert r.status_code == 200, r.json
    res = r.json
    assert res["kept"] > 0 and res["cancelled"] > 0
    since = datetime.combine(datetime.fromisoformat(first).date(), datetime.min.time(), tzinfo=TZ)
    rows = db.query("SELECT starts_at, status, caregiver_id FROM shifts WHERE patient_id = %s AND starts_at >= %s "
                    "AND status <> 'cancelled' ORDER BY starts_at", (pid, since))
    for row in rows:
        local = row["starts_at"].astimezone(TZ)
        assert local.isoweekday() != 7
        if local.isoweekday() <= 5:  # mesmos horários: continuam com a Ana
            assert (local.hour, row["status"], row["caregiver_id"]) == (8, "confirmed", ana)
        else:  # sábado novo: convite automático (Ana está livre à tarde)
            assert local.hour == 14 and row["status"] in ("offered", "open")
    assert any(r["status"] == "offered" for r in rows if r["starts_at"].astimezone(TZ).isoweekday() == 6
               and r["starts_at"] < datetime.now(TZ) + timedelta(days=14))
    assert "mudou a rotina" in outbox(db, kind="text")[-1]["params"]["text"]
    ag = api.get("/family/agenda").json["patients"][0]
    assert ag["routine"]["by_family"] and ag["routine"]["slots"][0]["preferred"]["id"] == ana
    # A central vê o que mudou.
    api.login(db.query("SELECT id FROM users WHERE role = 'admin'")[0]["id"])
    items = api.get("/family-activity").json["items"]
    assert items[0]["text"] == "mudou a rotina da semana" and items[0]["patient_name"] == "Dona Lúcia"


def test_routine_rules_nursing_locked_and_switch_off(api, db):
    pid, ana, bia, fam = _setup(api, db)
    tec = api.post("/caregivers", {"name": "Teo Técnico", "phone": "+5511900000009", "category": "tecnico_enfermagem",
                                   "coren": "SP-1"}).json["id"]
    assert tec
    r = api.post(f"/patients/{pid}/care-plan", {"slots": [
        {"weekday": 1, "start": "08:00", "duration_minutes": 240, "category": "cuidador"},
        {"weekday": 3, "start": "20:00", "duration_minutes": 720, "category": "tecnico_enfermagem"}]})
    assert r.status_code == 201
    api.login(fam)
    ag = api.get("/family/agenda").json["patients"][0]
    locked = [s for s in ag["routine"]["slots"] if s["locked"]]
    assert len(locked) == 1 and locked[0]["category"] == "tecnico_enfermagem"
    first = ag["routine"]["first_change_day"]
    bad = [([{"weekday": 2, "start": "08:00", "duration_minutes": 60}], "2 a 12 horas"),
           ([{"weekday": 2, "start": "08:15", "duration_minutes": 120}], "meia hora"),
           ([{"weekday": 2, "start": "08:00", "duration_minutes": 240}, {"weekday": 2, "start": "10:00", "duration_minutes": 240}], "sobrepõem"),
           ([{"weekday": 2, "start": "08:00", "duration_minutes": 240, "preferred_caregiver_id": bia}], "equipe")]
    for slots, err in bad:
        r = api.put(f"/family/patients/{pid}/routine", {"valid_from": first, "slots": slots})
        assert r.status_code == 422 and err in r.json["error"], (slots, r.json)
    # Só cuidador na terça: o técnico da quarta continua.
    r = api.put(f"/family/patients/{pid}/routine", {"valid_from": first, "slots": [{"weekday": 2, "start": "09:00", "duration_minutes": 300}]})
    assert r.status_code == 200, r.json
    cats = {(s["weekday"], s["category"]) for s in api.get("/family/agenda").json["patients"][0]["routine"]["slots"]}
    assert cats == {(2, "cuidador"), (3, "tecnico_enfermagem")}
    # O técnico continua com a central: a Dona Claudia não convida enfermagem.
    assert not db.query("SELECT 1 FROM shift_offers o JOIN shifts sh ON sh.id = o.shift_id "
                        "WHERE sh.patient_id = %s AND sh.required_category <> 'cuidador'", (pid,))
    # Coordenação desliga: a família só vê a agenda.
    api.login(db.query("SELECT id FROM users WHERE role = 'admin'")[0]["id"])
    assert api.patch(f"/patients/{pid}", {"family_schedules": False}).status_code == 200
    api.login(fam)
    ag = api.get("/family/agenda").json["patients"][0]
    assert ag["enabled"] is False and "routine" not in ag
    r = api.post(f"/family/patients/{pid}/shifts", {"date": _day(5).isoformat(), "start": "08:00", "minutes": 240})
    assert r.status_code == 409 and "coordenação" in r.json["error"]


def test_autofill_leaves_central_plans_alone(api, db):
    pid, ana, bia, fam = _setup(api, db)
    plan_every_day(api, pid)  # plano da central: ninguém é convidado sozinho
    from homecare import agenda
    agency_id = db.query("SELECT agency_id FROM patients WHERE id = %s", (pid,))[0]["agency_id"]
    with db.connection() as conn, conn.cursor() as cur:
        assert agenda.autofill(cur, agency_id, datetime.now(TZ)) == 0
    assert not outbox(db, kind="offer")


def test_nursing_shift_cancel_stays_with_central(api, db):
    pid, ana, bia, fam = _setup(api, db)
    sid = db.query("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category) "
                   "SELECT agency_id, id, now() + interval '5 days', now() + interval '5 days 2 hours', 'enfermeiro' "
                   "FROM patients WHERE id = %s RETURNING id", (pid,))[0]["id"]
    api.login(fam)
    r = api.post(f"/family/shifts/{sid}/cancel")
    assert r.status_code == 409 and "enfermagem" in r.json["error"]
    s = next(x for x in api.get("/family/agenda").json["patients"][0]["shifts"] if x["id"] == sid)
    assert s["can_cancel"] is False
