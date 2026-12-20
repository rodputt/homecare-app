"""Centrais separadas: o admin da limpeza só vê a limpeza, o do cuidado só o cuidado, o dono vê as duas."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.test_api import make_patient
from tests.test_cleaning import make_diarista, next_monday, visit


def central(db, agency, line, email, phone=None, role="admin"):
    return db.query("INSERT INTO users (agency_id, role, name, email, phone, status, service_line) "
                    "VALUES (%s, %s, %s, %s, %s, 'active', %s) RETURNING id",
                    (agency["id"], role, f"Central {line}", email, phone, line))[0]["id"]


def setup(api, db, agency):
    casa = make_patient(api, "Casa Pinheiros", service_line="cleaning", billing_visit_cents=15000)
    idoso = make_patient(api, "Dona Maria")
    lia = make_diarista(api, db)
    ana = api.post("/caregivers", {"name": "Ana", "phone": "+5511988880009", "category": "cuidador"}).json["id"]
    return {"casa": casa, "idoso": idoso, "lia": lia, "ana": ana,
            "limpeza": central(db, agency, "cleaning", "limpeza@example.com", "+5511911110001"),
            "cuidado": central(db, agency, "care", "cuidado@example.com", "+5511911110002")}


def test_each_central_sees_only_its_line(api, db, agency):
    t = setup(api, db, agency)
    assert {p["id"] for p in api.get("/patients").json} == {t["casa"], t["idoso"]}  # o dono vê tudo
    api.login(t["limpeza"])
    assert [p["id"] for p in api.get("/patients").json] == [t["casa"]]
    assert [c["id"] for c in api.get("/caregivers").json] == [t["lia"]]
    assert api.get(f"/patients/{t['idoso']}").status_code == 404
    assert api.get(f"/caregivers/{t['ana']}").status_code == 404
    assert all(p["service_line"] == "cleaning" for p in api.get("/patients?line=care").json)
    # cadastra sempre na própria central
    r = api.post("/patients", {"name": "Apto Moema", "service_line": "care"})
    assert r.status_code == 201 and r.json["service_line"] == "cleaning"
    r = api.post("/caregivers", {"name": "Bia", "phone": "+5511988880010", "category": "cuidador"})
    assert r.status_code == 422 and "category" in r.json["fields"]
    assert api.patch(f"/patients/{t['casa']}", {"service_line": "care"}).status_code == 422
    d = api.get("/analytics/overview").json
    assert d["team"]["total"] == 1 and d["patients"]["by_status"]["active"] == 2 and "whatsapp" not in d
    assert api.get("/whatsapp/outbox").status_code == 403
    api.login(t["cuidado"])
    assert [p["id"] for p in api.get("/patients").json] == [t["idoso"]]
    assert api.get(f"/patients/{t['casa']}").status_code == 404
    staff = {u["email"] for u in api.get("/staff").json}
    assert "limpeza@example.com" not in staff and "cuidado@example.com" in staff


def test_schedule_and_shifts_are_split(api, db, agency):
    t = setup(api, db, agency)
    sid = visit(api, t["casa"], next_monday()).json["id"]
    api.login(t["cuidado"])
    assert api.get(f"/shifts/{sid}").status_code == 404
    assert all(g["required_category"] != "diarista" for g in api.get("/schedule/gaps?days=30").json)
    api.login(t["limpeza"])
    assert [g["id"] for g in api.get("/schedule/gaps?days=30").json] == [sid]
    cands = api.get(f"/shifts/{sid}/candidates").json
    assert [c["caregiver_id"] for c in cands] == [t["lia"]]  # cuidadora nem aparece


def test_pay_periods_and_alerts_per_central(api, db, agency):
    t = setup(api, db, agency)
    db.query("UPDATE users SET status = 'active' WHERE id = %s", (t["ana"],))
    now = datetime.now(timezone.utc)
    items = {}
    for who, pid, cat in ((t["lia"], t["casa"], "diarista"), (t["ana"], t["idoso"], "cuidador")):
        start = now - timedelta(hours=30)
        sid = api.post("/shifts", {"patient_id": pid, "starts_at": start.isoformat(),
                                   "ends_at": (start + timedelta(hours=2)).isoformat(), "category": cat}).json["id"]
        db.query("UPDATE shifts SET caregiver_id = %s, status = 'completed' WHERE id = %s", (who, sid))
        from homecare.payroll import create_pay_item
        with db.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM shifts WHERE id = %s", (sid,))
            items[cat] = create_pay_item(cur, cur.fetchone())["id"]
    api.login(t["limpeza"])
    assert [i["id"] for i in api.get("/pay-items").json] == [items["diarista"]]
    assert api.post("/pay-items/approve", {"ids": [items["cuidador"]]}).status_code == 404
    assert api.post("/pay-items/approve", {"ids": [items["diarista"]]}).status_code == 200
    api.login(agency["admin_id"])
    assert api.post("/pay-items/approve", {"ids": [items["cuidador"]]}).status_code == 200
    today = datetime.now(timezone.utc).date()
    rng = {"starts_on": (today - timedelta(days=5)).isoformat(), "ends_on": (today + timedelta(days=1)).isoformat()}
    api.login(t["limpeza"])
    per = api.post("/pay-periods", {**rng, "service_line": "care"}).json
    assert per["service_line"] == "cleaning"
    closed = api.post(f"/pay-periods/{per['id']}/close").json
    assert closed["items_included"] == 1
    api.login(t["cuidado"])
    assert api.get(f"/pay-periods/{per['id']}").status_code == 404
    per2 = api.post("/pay-periods", rng)
    assert per2.status_code == 201 and per2.json["service_line"] == "care"  # mesmas datas, outra central
    assert api.post(f"/pay-periods/{per2.json['id']}/close").json["items_included"] == 1

    # Alertas: ocorrência numa casa de limpeza só vai para a central da limpeza (e para o dono).
    from homecare.messages import notify_staff
    db.query("UPDATE users SET phone = '+5511911110000' WHERE id = %s", (agency["admin_id"],))
    with db.connection() as conn, conn.cursor() as cur:
        assert notify_staff(cur, agency["id"], "x", "k1", line="cleaning") == 2
        assert notify_staff(cur, agency["id"], "x", "k2") == 3
    phones = {r["phone"] for r in db.query("SELECT phone FROM wa_outbox WHERE dedupe_key LIKE 'k1:%%'")}
    assert phones == {"+5511911110001", "+5511911110000"}



def test_profiles_follow_the_central(api, db, agency):
    """Perfis e fotos (profissional e idoso) também respeitam a central."""
    t = setup(api, db, agency)
    api.login(t["limpeza"])
    assert api.get(f"/caregivers/{t['lia']}/profile").status_code == 200
    assert api.get(f"/caregivers/{t['ana']}/profile").status_code == 404
    assert api.get(f"/patients/{t['casa']}/profile").status_code == 200
    assert api.get(f"/patients/{t['idoso']}/profile").status_code == 404
