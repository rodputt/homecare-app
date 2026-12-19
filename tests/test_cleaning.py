"""Eça Cleaner: a linha de limpeza no mesmo motor (diarista, visitas de 2h, preço por visita)."""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from tests.test_api import all_week, make_patient
from tests.test_billing import CPF, period
from tests.test_whatsapp import outbox

TZ = ZoneInfo("America/Sao_Paulo")
LIA = "+5511966660001"


# ------------------------------------------------------------------------------------------ regras puras

def test_diarista_and_care_never_cover_each_other():
    from homecare.scheduling import CAN_COVER, LINE_OF
    assert CAN_COVER["diarista"] == {"diarista"}
    assert all("diarista" not in CAN_COVER[c] for c in ("cuidador", "tecnico_enfermagem", "enfermeiro"))
    assert LINE_OF["diarista"] == "cleaning" and LINE_OF["cuidador"] == "care"


def test_cleaning_vocabulary():
    from homecare.lines import speak
    assert speak("Seu plantão com Dona Maria começou às 09:00.", "cleaning") == "Sua visita com Dona Maria começou às 09:00."
    assert speak("Check-in às 09:00. Bom plantão!", "cleaning") == "Check-in às 09:00. Boa visita!"
    assert speak("Seus próximos plantões:", "cleaning") == "Suas próximas visitas:"
    assert speak("Convocação de plantão (diarista):", "cleaning") == "Convocação de visita (diarista):"
    assert speak("Você não tem plantão em andamento.", "cleaning") == "Você não tem visita em andamento."
    assert speak("Seu plantão", "care") == "Seu plantão"


def test_third_day_in_same_home_is_blocked():
    from homecare.scheduling import CandidateInfo, ShiftInfo, Window, check_candidate
    mon = datetime(2027, 1, 4, 9, 0, tzinfo=TZ)
    cg = CandidateInfo(1, "Lia", "diarista", availability=[Window(d, 0, 1440) for d in range(1, 8)],
                       days_at_patient={mon.date(), (mon + timedelta(days=2)).date()})
    fri = ShiftInfo(mon + timedelta(days=4), mon + timedelta(days=4, hours=2), "diarista")
    v = check_candidate(fri, cg, TZ)
    assert not v.eligible and any("3º dia" in b for b in v.blockers)
    # Mesma casa, mesmo dia (duas visitas no dia) não conta dia novo.
    wed2 = ShiftInfo(mon + timedelta(days=2, hours=4), mon + timedelta(days=2, hours=6), "diarista")
    assert check_candidate(wed2, cg, TZ).eligible
    # Cuidado não tem essa regra.
    care = CandidateInfo(2, "Ana", "cuidador", availability=cg.availability, days_at_patient=cg.days_at_patient)
    assert check_candidate(ShiftInfo(fri.starts_at, fri.ends_at, "cuidador"), care, TZ).eligible


# ------------------------------------------------------------------------------------------ API

def make_diarista(api, db, name="Lia Faxina", phone=LIA, **kw):
    r = api.post("/caregivers", {"name": name, "phone": phone, "category": "diarista", **kw})
    assert r.status_code == 201, r.json
    cid = r.json["id"]
    assert r.json["coren"] is None
    assert api.put(f"/caregivers/{cid}/availability", all_week()).status_code == 200
    db.query("UPDATE users SET status = 'active' WHERE id = %s", (cid,))
    return cid


def visit(api, pid, day, hour=9, hours=2, category="diarista"):
    starts = datetime.combine(day, time(hour, 0), tzinfo=TZ)
    return api.post("/shifts", {"patient_id": pid, "starts_at": starts.isoformat(),
                                "ends_at": (starts + timedelta(hours=hours)).isoformat(), "category": category})


def next_monday():
    d = datetime.now(TZ).date() + timedelta(days=7)
    return d - timedelta(days=d.isoweekday() - 1)


def test_cleaning_home_takes_only_diaristas(api, db):
    casa = make_patient(api, "Casa Pinheiros", service_line="cleaning", billing_visit_cents=15000)
    idoso = make_patient(api, "Dona Maria")
    assert api.get("/patients?line=cleaning").json[0]["id"] == casa
    assert [p["id"] for p in api.get("/patients?line=care").json] == [idoso]
    slots = [{"weekday": 2, "start": "09:00", "duration_minutes": 120, "category": "cuidador"}]
    r = api.post(f"/patients/{casa}/care-plan", {"slots": slots})
    assert r.status_code == 422 and "diarista" in r.json["error"]
    slots[0]["category"] = "diarista"
    assert api.post(f"/patients/{casa}/care-plan", {"slots": slots}).status_code == 201
    assert api.post(f"/patients/{idoso}/care-plan", {"slots": slots}).status_code == 422
    assert visit(api, idoso, next_monday()).status_code == 422
    # Com visitas na agenda, a casa não troca de serviço.
    r = api.patch(f"/patients/{casa}", {"service_line": "care"})
    assert r.status_code == 409


def test_diarista_offer_speaks_cleaning_and_third_day_blocked(api, db):
    casa = make_patient(api, "Casa Pinheiros", service_line="cleaning")
    lia = make_diarista(api, db)
    mon = next_monday()
    ids = [visit(api, casa, mon + timedelta(days=d)).json["id"] for d in (0, 2, 4)]
    r = api.post(f"/shifts/{ids[0]}/assign", {"caregiver_id": lia})
    assert r.status_code == 200, r.json
    offer = outbox(db, kind="offer")[0]
    from homecare.messages import render
    assert offer["params"]["line"] == "cleaning"
    assert render("offer", offer["params"])["text"].startswith("Convocação de visita (diarista)")
    assert api.post(f"/shifts/{ids[1]}/assign", {"caregiver_id": lia, "confirmed": True}).status_code == 200
    cands = api.get(f"/shifts/{ids[2]}/candidates").json
    assert not cands[0]["eligible"] and any("3º dia" in b for b in cands[0]["blockers"])
    r = api.post(f"/shifts/{ids[2]}/assign", {"caregiver_id": lia})
    assert r.status_code == 409
    # Outra casa no mesmo dia: liberado.
    outra = make_patient(api, "Casa Moema", service_line="cleaning")
    sid = visit(api, outra, mon + timedelta(days=4), hour=14).json["id"]
    assert api.post(f"/shifts/{sid}/assign", {"caregiver_id": lia}).status_code == 200


def test_cleaning_invoice_is_per_visit(api, db):
    casa = make_patient(api, "Casa Pinheiros", service_line="cleaning", billing_visit_cents=15000)
    lia = make_diarista(api, db)
    r = api.post(f"/patients/{casa}/contacts", {"name": "Marcos", "phone": "+5511955550001", "is_payer": True,
                                                "cpf_cnpj": CPF})
    assert r.status_code == 201, r.json
    now = datetime.now(timezone.utc)
    for hours_ago, minutes in ((30, 110), (8, 125)):
        start = now - timedelta(hours=hours_ago)
        sid = api.post("/shifts", {"patient_id": casa, "starts_at": start.isoformat(),
                                   "ends_at": (start + timedelta(hours=2)).isoformat(), "category": "diarista"}).json["id"]
        db.query("UPDATE shifts SET caregiver_id = %s, status = 'completed' WHERE id = %s", (lia, sid))
        db.query("INSERT INTO attendances (shift_id, check_in_at, check_out_at, method) VALUES (%s, %s, %s, 'admin')",
                 (sid, start, start + timedelta(minutes=minutes)))
    p = period()
    row = api.get(f"/billing/preview?start={p['starts_on']}&end={p['ends_on']}").json[0]
    assert (row["shifts"], row["visit_cents"], row["amount_cents"], row["problem"]) == (2, 15000, 30000, None)
    inv = api.post("/invoices", p).json["created"][0]
    assert (inv["visits"], inv["visit_cents"], inv["amount_cents"]) == (2, 15000, 30000)
    assert api.post(f"/invoices/{inv['id']}/issue").status_code == 200
    text = outbox(db, kind="invoice")[0]["params"]["text"]
    assert "2 visitas de limpeza" in text and "R$ 300,00" in text


def test_diarista_app_and_cleaning_client_portal_get_cleaning_theme(api, db, agency):
    lia = make_diarista(api, db)
    api.login(lia)
    assert 'data-line="cleaning"' in api.c.get("/app").get_data(as_text=True)
    api.login(agency["admin_id"])
    ana = api.post("/caregivers", {"name": "Ana", "phone": "+5511988880009", "category": "cuidador"}).json["id"]
    db.query("UPDATE users SET status = 'active' WHERE id = %s", (ana,))
    api.login(ana)
    assert 'data-line="care"' in api.c.get("/app").get_data(as_text=True)
    api.login(agency["admin_id"])
    casa = make_patient(api, "Casa Pinheiros", service_line="cleaning")
    marcos = db.query("INSERT INTO users (agency_id, role, name, phone, status) VALUES (%s, 'family', 'Marcos', "
                      "'+5511955550009', 'active') RETURNING id", (agency["id"],))[0]["id"]
    db.query("INSERT INTO patient_contacts (patient_id, user_id, name) VALUES (%s, %s, 'Marcos')", (casa, marcos))
    api.login(marcos)
    assert 'data-line="cleaning"' in api.c.get("/familia").get_data(as_text=True)
