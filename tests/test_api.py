"""Fluxo completo da fase 1 contra um Postgres real."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

TZ = ZoneInfo("America/Sao_Paulo")


def today():
    return datetime.now(TZ).date()


def all_week(start="00:00", end="24:00"):
    return {"windows": [{"weekday": d, "start": start, "end": end} for d in range(1, 8)]}


def make_caregiver(api, name, phone, **kw):
    r = api.post("/caregivers", {"name": name, "phone": phone, "category": "cuidador", **kw})
    assert r.status_code == 201, r.json
    cid = r.json["id"]
    assert api.put(f"/caregivers/{cid}/availability", all_week()).status_code == 200
    return cid


def make_patient(api, name="Dona Maria", **kw):
    r = api.post("/patients", {"name": name, "lat": -23.55, "lng": -46.63, **kw})
    assert r.status_code == 201, r.json
    return r.json["id"]


def plan_every_day(api, pid, start="08:00", minutes=240, **kw):
    slots = [{"weekday": d, "start": start, "duration_minutes": minutes, "category": "cuidador", **kw}
             for d in range(1, 8)]
    r = api.post(f"/patients/{pid}/care-plan", {"slots": slots, "tasks": [{"title": "Medicação oral",
                                                                              "suggested_time": "09:00"}]})
    assert r.status_code == 201, r.json
    return r.json


def first_gap(api):
    gaps = api.get("/schedule/gaps?days=30").json
    return gaps[0]


# ------------------------------------------------------------------------------------------ acesso

def test_requires_login(app, agency):
    c = app.test_client()
    assert c.get("/api/v1/patients").status_code == 401
    assert c.get("/healthz").status_code == 200


def test_mutations_require_json_and_same_origin(api):
    r = api.c.post("/api/v1/patients", data="name=x", content_type="application/x-www-form-urlencoded")
    assert r.status_code == 415
    r = api.c.post("/api/v1/patients", json={"name": "X"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = api.c.post("/api/v1/patients", json={"name": "X"}, headers={"Origin": "http://localhost"})
    assert r.status_code == 201


def test_disabled_user_loses_access(api, db, agency):
    db.query("UPDATE users SET status = 'disabled' WHERE id = %s", (agency["admin_id"],))
    assert api.get("/me").status_code == 401


def test_validation_errors_are_listed(api):
    r = api.post("/caregivers", {"name": "", "phone": "123", "category": "medico"})
    assert r.status_code == 422
    assert set(r.json["fields"]) >= {"name", "phone", "category"}
    r = api.post("/caregivers", {"name": "Téc", "phone": "11999990000", "category": "tecnico_enfermagem"})
    assert r.status_code == 422 and "coren" in r.json["fields"]


def test_coordinator_cannot_create_caregiver(api, db, agency):
    r = api.post("/staff", {"name": "Caio", "email": "caio@example.com", "role": "coordinator"})
    assert r.status_code == 201
    db.query("UPDATE users SET status = 'active' WHERE id = %s", (r.json["id"],))
    api.login(r.json["id"])
    assert api.post("/caregivers", {"name": "X", "phone": "+5511999990001", "category": "cuidador"}).status_code == 403
    assert api.get("/patients").status_code == 200


# ------------------------------------------------------------------------------------------ agenda

def test_plan_generates_shifts_idempotently(api, db):
    pid = make_patient(api)
    plan = plan_every_day(api, pid)
    assert plan["shifts_created"] >= 26  # de amanhã até hoje + 28 dias
    assert plan["tasks"][0]["suggested_time"] == "09:00"
    again = api.post("/schedule/generate", {"days": 28}).json
    assert again["shifts_created"] == 0
    count = db.query("SELECT count(*) AS n FROM shifts")[0]["n"]
    assert count == plan["shifts_created"]


def test_weekly_schedule_and_gaps(api):
    pid = make_patient(api)
    plan_every_day(api, pid)
    start = today() + timedelta(days=1)
    week = api.get(f"/schedule?from={start}&to={start + timedelta(days=6)}").json
    assert week["total"] == 7
    assert all(len(v) == 1 for v in week["days"].values())
    gaps = api.get("/schedule/gaps?days=7").json
    assert gaps and gaps[0]["status"] == "open"
    assert gaps[0]["urgency"] in ("critical", "high", "medium", "low")


def test_assign_offer_accept_and_overlap_blocked(api, db):
    p1, p2 = make_patient(api, "Dona Maria"), make_patient(api, "Seu João")
    plan_every_day(api, p1)
    plan_every_day(api, p2)
    ana = make_caregiver(api, "Ana Cuidadora", "+5511988880001")
    s1 = api.get(f"/schedule/gaps?days=30").json
    shift_a = next(s for s in s1 if s["patient_id"] == p1)
    shift_b = next(s for s in s1 if s["patient_id"] == p2 and s["starts_at"] == shift_a["starts_at"])

    cands = api.get(f"/shifts/{shift_a['id']}/candidates").json
    assert cands[0]["caregiver_id"] == ana and cands[0]["eligible"]

    r = api.post(f"/shifts/{shift_a['id']}/assign", {"caregiver_id": ana})
    assert r.status_code == 200, r.json
    assert r.json["status"] == "offered" and r.json["offers"][0]["response"] == "pending"

    # Mesmo horário em outro idoso: bloqueado pelas regras...
    r = api.post(f"/shifts/{shift_b['id']}/assign", {"caregiver_id": ana})
    assert r.status_code == 409 and any("mesmo horário" in b for b in r.json["blockers"])
    # ...e pelo banco, mesmo forçando.
    r = api.post(f"/shifts/{shift_b['id']}/assign", {"caregiver_id": ana, "force": True, "reason": "teste"})
    assert r.status_code == 409

    # Cuidadora aceita a própria convocação.
    api.login(ana)
    db.query("UPDATE users SET status = 'active' WHERE id = %s", (ana,))
    r = api.post(f"/shifts/{shift_a['id']}/response", {"accepted": True})
    assert r.status_code == 200 and r.json["status"] == "confirmed"
    mine = api.get("/schedule?from={0}&to={0}".format(shift_a["starts_at"][:10])).json
    assert [s["id"] for v in mine["days"].values() for s in v] == [shift_a["id"]]
    assert api.get(f"/shifts/{shift_b['id']}").status_code == 403
    assert api.get("/patients").status_code == 403

    audit = db.query("SELECT action FROM audit_log WHERE entity = 'shifts' AND entity_id = %s ORDER BY id",
                     (shift_a["id"],))
    assert [a["action"] for a in audit] == ["shift:open->offered", "shift:offered->confirmed"]


def test_decline_reopens_and_release_and_cancel(api, db):
    pid = make_patient(api)
    plan_every_day(api, pid)
    ana = make_caregiver(api, "Ana", "+5511988880001")
    gap = first_gap(api)
    api.post(f"/shifts/{gap['id']}/assign", {"caregiver_id": ana})
    r = api.post(f"/shifts/{gap['id']}/response", {"accepted": False, "channel": "phone"})
    assert r.json["status"] == "open" and r.json["caregiver_id"] is None

    r = api.post(f"/shifts/{gap['id']}/assign", {"caregiver_id": ana, "confirmed": True, "channel": "phone"})
    assert r.json["status"] == "confirmed"
    assert api.post(f"/shifts/{gap['id']}/release", {}).status_code == 422
    r = api.post(f"/shifts/{gap['id']}/release", {"reason": "cuidadora adoeceu"})
    assert r.json["status"] == "open"
    r = api.post(f"/shifts/{gap['id']}/cancel", {"reason": "idoso internado"})
    assert r.json["status"] == "cancelled"
    assert api.post(f"/shifts/{gap['id']}/assign", {"caregiver_id": ana}).status_code == 409


def test_checked_in_shift_cannot_be_cancelled(api, db):
    pid = make_patient(api)
    plan_every_day(api, pid)
    ana = make_caregiver(api, "Ana", "+5511988880001")
    gap = first_gap(api)
    api.post(f"/shifts/{gap['id']}/assign", {"caregiver_id": ana, "confirmed": True})
    db.query("UPDATE shifts SET status = 'in_progress' WHERE id = %s", (gap["id"],))
    r = api.post(f"/shifts/{gap['id']}/cancel", {"reason": "teste"})
    assert r.status_code == 409


def test_force_needs_admin_reason_and_is_audited(api, db):
    pid = make_patient(api)
    plan_every_day(api, pid, minutes=720)  # 12h passa do limite diário de 8h
    ana = make_caregiver(api, "Ana", "+5511988880001")
    gap = first_gap(api)
    r = api.post(f"/shifts/{gap['id']}/assign", {"caregiver_id": ana})
    assert r.status_code == 409 and any("limite diário" in b for b in r.json["blockers"])
    assert api.post(f"/shifts/{gap['id']}/assign", {"caregiver_id": ana, "force": True}).status_code == 403
    r = api.post(f"/shifts/{gap['id']}/assign", {"caregiver_id": ana, "force": True,
                                                 "reason": "escala 12x36 prevista em acordo coletivo"})
    assert r.status_code == 200 and r.json["warnings"]
    assert db.query("SELECT count(*) AS n FROM audit_log WHERE action = 'shift:force_assign'")[0]["n"] == 1


def test_plan_change_cancels_open_and_returns_assigned(api, db):
    pid = make_patient(api)
    plan_every_day(api, pid)
    ana = make_caregiver(api, "Ana", "+5511988880001")
    gaps = api.get("/schedule/gaps?days=30").json
    later = [g for g in gaps if g["starts_at"][:10] >= str(today() + timedelta(days=10))]
    api.post(f"/shifts/{later[0]['id']}/assign", {"caregiver_id": ana, "confirmed": True})

    new_from = today() + timedelta(days=10)
    r = api.post(f"/patients/{pid}/care-plan", {"valid_from": str(new_from), "slots": [
        {"weekday": d, "start": "14:00", "duration_minutes": 240, "category": "cuidador"} for d in range(1, 8)]})
    assert r.status_code == 201, r.json
    assert [s["id"] for s in r.json["shifts_to_review"]] == [later[0]["id"]]
    old_open_after = db.query(
        "SELECT count(*) AS n FROM shifts sh JOIN care_plan_slots s ON s.id = sh.slot_id "
        "WHERE s.care_plan_id <> %s AND sh.starts_at >= %s AND sh.status = 'open'",
        (r.json["id"], datetime.combine(new_from, datetime.min.time(), tzinfo=TZ)))[0]["n"]
    assert old_open_after == 0
    history = api.get(f"/patients/{pid}/care-plans").json
    assert history[1]["valid_to"] == str(new_from - timedelta(days=1))
    # Mesma data de novo: recusado.
    r = api.post(f"/patients/{pid}/care-plan", {"valid_from": str(new_from), "slots": [
        {"weekday": 1, "start": "14:00", "duration_minutes": 240, "category": "cuidador"}]})
    assert r.status_code == 409


def test_time_off_reports_affected_shifts(api):
    pid = make_patient(api)
    plan_every_day(api, pid)
    ana = make_caregiver(api, "Ana", "+5511988880001")
    gap = first_gap(api)
    api.post(f"/shifts/{gap['id']}/assign", {"caregiver_id": ana, "confirmed": True})
    r = api.post(f"/caregivers/{ana}/time-off", {"starts_at": gap["starts_at"], "ends_at": gap["ends_at"],
                                                 "reason": "atestado"})
    assert r.status_code == 201
    assert [s["id"] for s in r.json["affected_shifts"]] == [gap["id"]]
    cands = api.get(f"/shifts/{gap['id']}/candidates").json
    assert any("folga" in b for b in cands[0]["blockers"])


def test_worker_expires_offers_and_is_idempotent(api, db, app):
    import worker
    pid = make_patient(api)
    plan_every_day(api, pid)
    ana = make_caregiver(api, "Ana", "+5511988880001")
    gap = first_gap(api)
    api.post(f"/shifts/{gap['id']}/assign", {"caregiver_id": ana})
    db.query("UPDATE shift_offers SET expires_at = now() - interval '1 minute'")
    with app.app_context():
        stats = worker.run_once()
        assert stats["offers_expired"] == 1
        assert worker.run_once()["shifts_created"] == 0
    shift = api.get(f"/shifts/{gap['id']}").json
    assert shift["status"] == "open" and shift["offers"][-1]["response"] == "expired"


def test_extra_shift_outside_plan(api):
    pid = make_patient(api)
    start = datetime.combine(today() + timedelta(days=5), datetime.min.time(), tzinfo=TZ) + timedelta(hours=9)
    r = api.post("/shifts", {"patient_id": pid, "starts_at": start.isoformat(),
                             "ends_at": (start + timedelta(hours=3)).isoformat(), "category": "enfermeiro"})
    assert r.status_code == 201 and r.json["slot_id"] is None
    r = api.post("/shifts", {"patient_id": pid, "starts_at": "2027-01-01T09:00:00", "ends_at": "2027-01-01T10:00:00",
                             "category": "cuidador"})
    assert r.status_code == 422  # sem fuso


@pytest.mark.parametrize("bad", [
    {"slots": []},
    {"slots": [{"weekday": 8, "start": "07:00", "duration_minutes": 60, "category": "cuidador"}]},
    {"slots": [{"weekday": 1, "start": "25:00", "duration_minutes": 60, "category": "cuidador"}]},
    {"slots": [{"weekday": 1, "start": "07:00", "duration_minutes": 5, "category": "cuidador"}]},
    {"valid_from": "2020-01-01", "slots": [{"weekday": 1, "start": "07:00", "duration_minutes": 60,
                                            "category": "cuidador"}]},
])
def test_plan_validation(api, bad):
    pid = make_patient(api)
    assert api.post(f"/patients/{pid}/care-plan", bad).status_code == 422
