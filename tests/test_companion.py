"""Companhia (fase 1): família pede visita curta, cuidadora que topa companhia é convidada, preço por hora próprio."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from tests.test_api import make_caregiver, make_patient
from tests.test_billing import CPF, period
from tests.test_familia import _family
from tests.test_whatsapp import outbox

TZ = ZoneInfo("America/Sao_Paulo")


# ------------------------------------------------------------------------------------------ regras puras

def test_only_companion_caregivers_get_companion_visits():
    from homecare.scheduling import CandidateInfo, ShiftInfo, Window, check_candidate
    mon = datetime(2027, 1, 4, 14, 0, tzinfo=TZ)
    week = [Window(d, 0, 1440) for d in range(1, 8)]
    visit = ShiftInfo(mon, mon + timedelta(hours=2), "cuidador", companion=True)
    no = check_candidate(visit, CandidateInfo(1, "Ana", "cuidador", availability=week), TZ)
    assert not no.eligible and "não faz visitas de companhia" in no.blockers
    assert check_candidate(visit, CandidateInfo(1, "Ana", "cuidador", availability=week, does_companion=True), TZ).eligible
    # Plantão de cuidado comum não exige nada disso.
    assert check_candidate(ShiftInfo(mon, mon + timedelta(hours=2), "cuidador"),
                           CandidateInfo(1, "Ana", "cuidador", availability=week), TZ).eligible


def test_price_mixes_care_and_companion_hours():
    from homecare.billing import price
    shifts = [{"minutes": 240, "purpose": None}, {"minutes": 120, "purpose": "consulta"}]
    pr = price({"billing_hourly_cents": 3000, "billing_companion_cents": 4500}, shifts)
    assert pr["amount_cents"] == 4 * 3000 + 2 * 4500
    assert price({"billing_hourly_cents": 3000}, shifts[1:])["amount_cents"] == 2 * 6500  # valor padrão


# ------------------------------------------------------------------------------------------ API

def _setup(api, db):
    pid = make_patient(api, "Dona Lúcia", billing_hourly_cents=3000)
    ana = make_caregiver(api, "Ana Souza", "+5511900000001", lat=-23.55, lng=-46.63)
    bia = make_caregiver(api, "Bia Lima", "+5511900000002", lat=-23.56, lng=-46.64)
    db.query("UPDATE users SET status = 'active' WHERE id IN (%s, %s)", (ana, bia))
    fam = _family(db, pid)
    return pid, ana, bia, fam


def _tomorrow():
    return (datetime.now(TZ) + timedelta(days=2)).date().isoformat()


def test_family_requests_and_closest_companion_is_invited(api, db):
    pid, ana, bia, fam = _setup(api, db)
    # Só quem topou companhia é convidado: Bia (pela própria conta) e não Ana.
    api.login(bia)
    assert api.put("/my/companion", {"enabled": True}).json == {"does_companion": True}
    api.login(fam)
    r = api.post(f"/family/patients/{pid}/companion", {"date": _tomorrow(), "start": "14:00", "minutes": 120,
                                                        "purpose": "consulta", "note": "Cardiologista às 15h"})
    assert r.status_code == 201, r.json
    v = r.json
    assert v["status"] == "offered" and v["purpose_label"] == "Consulta" and v["caregiver"] is None  # nome só depois do aceite
    row = db.query("SELECT caregiver_id, required_category, requested_by, family_note FROM shifts WHERE id = %s", (v["id"],))[0]
    assert row["caregiver_id"] == bia and row["requested_by"] == fam and row["family_note"] == "Cardiologista às 15h"
    msg = outbox(db, kind="offer")[-1]
    assert "companhia: levar à consulta" in msg["params"]["category"]
    lst = api.get("/family/companion").json
    assert lst["patients"][0]["hourly_cents"] == 6500 and lst["patients"][0]["upcoming"][0]["id"] == v["id"]
    assert {p["value"] for p in lst["purposes"]} >= {"conversa", "consulta", "mercado"}


def test_request_rules(api, db):
    pid, ana, bia, fam = _setup(api, db)
    api.login(fam)
    # The lead-time case must be inside the allowed 07:00–21:00 window
    # regardless of when CI runs, so it exercises lead time, not opening hours.
    soon = datetime.now(TZ).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    if soon.hour >= 21:
        soon = (soon + timedelta(days=1)).replace(hour=7)
    elif soon.hour < 7:
        soon = soon.replace(hour=7)
    bad = [({"date": soon.date().isoformat(), "start": soon.strftime("%H:00"), "minutes": 60}, "12 horas"),
           ({"date": _tomorrow(), "start": "05:00", "minutes": 60}, "07:00"),
           ({"date": _tomorrow(), "start": "20:00", "minutes": 120}, "21:00"),
           ({"date": _tomorrow(), "start": "10:00", "minutes": 90}, "1 a 4 horas")]
    for b, err in bad:
        r = api.post(f"/family/patients/{pid}/companion", {"purpose": "conversa", **b})
        assert r.status_code == 422 and err in r.json["error"], (b, r.json)
    # Ninguém topou companhia: a visita fica aberta para a coordenação escalar.
    r = api.post(f"/family/patients/{pid}/companion", {"date": _tomorrow(), "start": "10:00", "minutes": 60,
                                                        "purpose": "conversa"})
    assert r.status_code == 201 and r.json["status"] == "open"
    # Família de outro idoso não vê nem pede.
    other = make_patient(api.login(db.query("SELECT id FROM users WHERE role = 'admin'")[0]["id"]), "Seu João")
    api.login(fam)
    assert api.post(f"/family/patients/{other}/companion", {"date": _tomorrow(), "start": "10:00", "minutes": 60,
                                                            "purpose": "conversa"}).status_code == 404
    # Limpeza não tem companhia na fase 1.
    admin = db.query("SELECT id FROM users WHERE role = 'admin'")[0]["id"]
    casa = make_patient(api.login(admin), "Casa Marcos", service_line="cleaning", billing_visit_cents=15000)
    db.query("INSERT INTO patient_contacts (patient_id, user_id, name) VALUES (%s, %s, 'Rita')", (casa, fam))
    api.login(fam)
    r = api.post(f"/family/patients/{casa}/companion", {"date": _tomorrow(), "start": "10:00", "minutes": 60,
                                                         "purpose": "conversa"})
    assert r.status_code == 422 and "Home Care" in r.json["error"]


def test_cancel_and_rate(api, db):
    pid, ana, bia, fam = _setup(api, db)
    db.query("UPDATE caregivers SET does_companion = true WHERE user_id = %s", (ana,))
    api.login(fam)
    sid = api.post(f"/family/patients/{pid}/companion", {"date": _tomorrow(), "start": "10:00", "minutes": 60,
                                                          "purpose": "mercado"}).json["id"]
    # Ainda não aconteceu: não dá para avaliar.
    assert api.post(f"/family/companion/{sid}/rating", {"stars": 5}).status_code == 409
    assert api.post(f"/family/companion/{sid}/cancel").status_code == 200
    assert db.query("SELECT status, cancel_reason FROM shifts WHERE id = %s", (sid,))[0] == \
        {"status": "cancelled", "cancel_reason": "cancelada pela família"}
    # Visita feita: avalia; nota baixa vira alerta na auditoria.
    sid2 = api.post(f"/family/patients/{pid}/companion", {"date": _tomorrow(), "start": "15:00", "minutes": 60,
                                                           "purpose": "passeio"}).json["id"]
    db.query("UPDATE shifts SET status = 'completed', caregiver_id = %s WHERE id = %s", (ana, sid2))
    assert api.post(f"/family/companion/{sid2}/rating", {"stars": 2, "note": "Chegou atrasada"}).status_code == 200
    assert db.query("SELECT rating FROM shifts WHERE id = %s", (sid2,))[0]["rating"] == 2
    assert db.query("SELECT count(*) AS n FROM audit_log WHERE action = 'companion:low_rating'")[0]["n"] == 1
    past = api.get("/family/companion").json["patients"][0]["past"]
    assert past[0]["rating"] == 2 and past[0]["caregiver"]["name"] == "Ana Souza"


def test_companion_hours_go_on_the_family_invoice(api, db):
    pid, ana, bia, fam = _setup(api, db)
    db.query("UPDATE patients SET billing_companion_cents = 4500 WHERE id = %s", (pid,))
    cid = db.query("INSERT INTO patient_contacts (patient_id, name, is_payer, cpf_cnpj) VALUES (%s, 'Rita', true, %s) "
                   "RETURNING id", (pid, CPF))[0]["id"]
    assert cid
    agency = db.query("SELECT agency_id FROM patients WHERE id = %s", (pid,))[0]["agency_id"]
    start = datetime.now(timezone.utc) - timedelta(days=1)
    for purpose, hours in ((None, 4), ("conversa", 2)):
        sid = db.query("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category, caregiver_id, "
                       "status, purpose) VALUES (%s, %s, %s, %s, 'cuidador', %s, 'completed', %s) RETURNING id",
                       (agency, pid, start, start + timedelta(hours=hours), ana, purpose))[0]["id"]
        db.query("INSERT INTO attendances (shift_id, check_in_at, check_out_at, method) VALUES (%s, %s, %s, 'admin')",
                 (sid, start, start + timedelta(hours=hours)))
        start += timedelta(hours=5)
    r = api.post("/invoices", {"patient_ids": [pid], **period()})
    assert r.status_code == 201 and not r.json["skipped"], r.json
    assert r.json["created"][0]["amount_cents"] == 4 * 3000 + 2 * 4500
