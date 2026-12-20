"""App da família: entrevista do perfil do idoso, quem pode ver, equipe com "combina" e área de pagamento."""
from __future__ import annotations

import io

from homecare import elder as E

from tests.test_billing import CPF, billable, drafts, worked  # noqa: F401  (billable é fixture)
from tests.test_whatsapp import team  # noqa: F401  (team é fixture)


def _jpeg() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (900, 1200), (120, 140, 200)).save(out, "JPEG")
    return out.getvalue()


def _family(db, pid, *, payer_contact=None):
    agency = db.query("SELECT agency_id FROM patients WHERE id = %s", (pid,))[0]["agency_id"]
    uid = db.query("INSERT INTO users (agency_id, role, name, email, status) VALUES (%s, 'family', 'Rita Lima', "
                   "'rita.fam@example.com', 'active') RETURNING id", (agency,))[0]["id"]
    if payer_contact:
        db.query("UPDATE patient_contacts SET user_id = %s WHERE id = %s", (uid, payer_contact))
    else:
        db.query("INSERT INTO patient_contacts (patient_id, user_id, name, relation) VALUES (%s, %s, 'Rita Lima', 'filha')",
                 (pid, uid))
    return uid


# ------------------------------------------------------------------------------------------ regras puras

def test_questions_use_the_name_and_gender():
    qs = {q["id"]: q for q in E.questions_for("care", "Dona Lúcia")}
    assert qs["chamar"]["ask"] == "Como a Dona Lúcia gosta de ser chamada?"
    assert "Mais quieta" in [o["label"] for o in qs["jeito"]["options"]]
    assert E.questions_for("care", "Seu João")[1]["ask"].endswith("chamado?")
    assert E.questions_for("care", "Maria Souza")[1]["ask"] == "Como Maria gosta de ser chamado(a)?"
    cleaning = [q["id"] for q in E.questions_for("cleaning", "Casa Marcos")]
    assert cleaning[0] == "foto" and cleaning[-1] == "sobre" and "saude" not in cleaning and "quartos" in cleaning


def test_answers_are_validated():
    import pytest
    from homecare.http import ApiError
    ok = E.clean_answers({"saude": ["parkinson", "alzheimer"], "chamar": " Vó Lu ", "mobilidade": "andador"}, "care")
    assert ok == {"saude": ["alzheimer", "parkinson"], "chamar": "Vó Lu", "mobilidade": "andador"}
    for bad in ({"saude": ["nenhuma", "avc"]}, {"mobilidade": "voando"}, {"quartos": "2"}, {"jeito": ["conversa", "quieto", "alegre", "esquece"]}):
        with pytest.raises(ApiError):
            E.clean_answers(bad, "care")


def test_matches_compare_needs_with_the_caregiver_profile():
    elder = {"saude": ["alzheimer", "diabetes"], "ajuda": ["banho", "noite"], "casa": ["animais"], "jeito": ["esquece", "agitado_noite"]}
    cg = {"especialidades": ["alzheimer"], "cuidados": ["banho", "comida"], "extras": ["pets", "pernoite"], "jeito": ["paciencia"]}
    assert E.matches(elder, cg) == ["Alzheimer e demência", "Banho e higiene", "Faz pernoite", "Paciência", "Gosta de animais"]
    assert E.matches({}, cg) == [] and E.matches(elder, {}) == []


# ------------------------------------------------------------------------------------------ API

def test_family_interview_photo_and_who_sees_it(api, db, team, agency):
    pid = team["pid"]
    rita = _family(db, pid)
    api.login(rita)
    ov = api.get("/family/overview").json
    assert ov["ask_profile"] == pid and ov["patients"][0]["profile_done"] is False

    r = api.get(f"/family/patients/{pid}/profile")
    assert r.status_code == 200 and r.json["questions"][0]["kind"] == "photo" and r.json["done"] is False
    assert api.put(f"/family/patients/{pid}/profile", {"answers": {"saude": ["xyz"]}}).status_code == 422
    r = api.put(f"/family/patients/{pid}/profile", {"answers": {"chamar": "Vó Lu", "gostos": ["musica", "plantas"],
                                                                 "ajuda": ["banho"], "casa": ["animais"]}})
    assert r.status_code == 200 and "Vó Lu" in r.json["suggested_about"] and "música" in r.json["suggested_about"]
    r = api.c.post(f"/api/v1/family/patients/{pid}/photo", data={"photo": (io.BytesIO(_jpeg()), "f.jpg")},
                   content_type="multipart/form-data", headers={"Origin": "http://localhost"})
    assert r.status_code == 201 and r.json["photo_url"]
    r = api.put(f"/family/patients/{pid}/profile", {"about": "Adora samba.", "done": True})
    card = r.json["card"]
    assert r.json["done"] and card["bio"] == "Adora samba." and card["facts"][0]["text"] == "“Vó Lu”"
    assert {"label": "Tem animal de estimação", "icon": "paw"} in card["badges"]
    assert api.get("/family/overview").json["ask_profile"] is None
    assert api.get(f"/patients/{pid}/photo").status_code == 200

    # A equipe vê; o profissional com plantão com o idoso vê; outro idoso não aparece para a família.
    api.login(agency["admin_id"])
    assert api.get(f"/patients/{pid}/profile").json["bio"] == "Adora samba."
    other = api.post("/patients", {"name": "Seu Zé", "lat": -23.5, "lng": -46.6}).json["id"]
    api.login(rita)
    assert api.get(f"/family/patients/{other}/profile").status_code == 404
    assert api.get(f"/patients/{other}/profile").status_code == 404
    api.login(team["ana"])
    assert api.get(f"/patients/{pid}/profile").status_code == 404  # ainda sem plantão com ele
    api.login(agency["admin_id"])
    worked(api, db, team, 30, 240)
    api.login(team["ana"])
    assert api.get(f"/patients/{pid}/profile").status_code == 200


def test_team_shows_matches(api, db, team):
    pid = team["pid"]
    worked(api, db, team, 30, 240)
    db.query("UPDATE caregivers SET profile = '{\"especialidades\": [\"alzheimer\"], \"cuidados\": [\"banho\"]}' "
             "WHERE user_id = %s", (team["ana"],))
    rita = _family(db, pid)
    api.login(rita)
    api.put(f"/family/patients/{pid}/profile", {"answers": {"saude": ["alzheimer"], "ajuda": ["banho", "comida"]}})
    t = api.get(f"/family/patients/{pid}/team").json["team"]
    ana = next(x for x in t if x["id"] == team["ana"])
    assert ana["done"] == 1 and ana["matches"] == ["Alzheimer e demência", "Banho e higiene"] and "phone" not in ana


def test_billing_area_month_preview_invoice_detail_and_payer(api, db, team, billable):
    pid = team["pid"]
    drafts(api)
    inv = db.query("SELECT id FROM invoices")[0]["id"]
    api.post(f"/invoices/{inv}/issue")  # manual (sem Asaas): fica pendente
    worked(api, db, team, 3, 120)  # plantão novo, ainda fora de fatura: entra na prévia do mês
    rita = _family(db, pid, payer_contact=billable["contact"])
    api.login(rita)
    b = api.get("/family/billing").json["patients"][0]
    assert b["hourly_cents"] == 4500 and b["open_count"] == 1 and b["open_cents"] == 38250
    # a prévia do mês é o que ainda não foi faturado (o plantão novo, se caiu neste mês)
    assert b["month"]["amount_cents"] == round(b["month"]["minutes"] * 4500 / 60)
    assert b["payer"]["is_me"] and b["payer"]["doc"] == "•••.982.247-••" and b["payer"]["ready"]
    d = api.get(f"/family/invoices/{inv}").json
    assert d["amount_cents"] == 38250 and [i["minutes"] for i in d["items"]] == [240, 270] and d["items"][0]["caregiver"]

    assert api.put(f"/family/patients/{pid}/payer", {"cpf_cnpj": "123"}).status_code == 422
    r = api.put(f"/family/patients/{pid}/payer", {"email": "nova@example.com", "cpf_cnpj": "11.222.333/0001-81"})
    assert r.status_code == 200 and r.json["patients"][0]["payer"]["email"] == "nova@example.com"
    row = db.query("SELECT cpf_cnpj, asaas_customer_id FROM patient_contacts WHERE id = %s", (billable["contact"],))[0]
    assert row["cpf_cnpj"] == "11222333000181" and row["asaas_customer_id"] is None

    # Quem não paga não muda o pagador; e não vê fatura de outro idoso.
    other = db.query("INSERT INTO users (agency_id, role, name, email, status) SELECT agency_id, 'family', 'Tio', 'tio@example.com', "
                                     "'active' FROM patients WHERE id = %s RETURNING id", (pid,))[0]["id"]
    db.query("INSERT INTO patient_contacts (patient_id, user_id, name) VALUES (%s, %s, 'Tio')", (pid, other))
    api.login(other)
    assert api.put(f"/family/patients/{pid}/payer", {"email": "x@example.com"}).status_code == 403
    assert api.get("/family/billing").json["patients"][0]["payer"]["is_me"] is False
    outro = db.query("INSERT INTO patients (agency_id, name) SELECT agency_id, 'Outro' FROM patients WHERE id = %s "
                     "RETURNING id", (pid,))[0]["id"]
    db.query("UPDATE invoices SET patient_id = %s", (outro,))
    assert api.get(f"/family/invoices/{inv}").status_code == 404


def test_staff_pages_work_with_elder_photo(api, db, team, agency):
    """A foto do idoso (bytes) não pode quebrar a lista de clientes, a ficha nem a edição (audit_log)."""
    pid = team["pid"]
    rita = _family(db, pid)
    api.login(rita)
    r = api.c.post(f"/api/v1/family/patients/{pid}/photo", data={"photo": (io.BytesIO(_jpeg()), "f.jpg")},
                   content_type="multipart/form-data", headers={"Origin": "http://localhost"})
    assert r.status_code == 201
    api.login(agency["admin_id"])
    lst = api.get("/patients")
    assert lst.status_code == 200 and lst.json[0]["photo_url"] and "photo" not in lst.json[0]
    assert api.get(f"/patients/{pid}").status_code == 200
    assert api.patch(f"/patients/{pid}", {"notes": "ok"}).status_code == 200
    coord = db.query("INSERT INTO users (agency_id, role, name, email, status) VALUES (%s, 'coordinator', 'Coord', "
                     "'coord@example.com', 'active') RETURNING id", (agency["id"],))[0]["id"]
    api.login(coord)
    assert api.get("/patients").status_code == 200


def test_profile_screens_both_ways(api, db, team, agency):
    pid = team["pid"]
    rita = _family(db, pid)
    api.login(rita)
    api.put(f"/family/patients/{pid}/profile", {"answers": {"saude": ["alzheimer"]}, "about": "Adora samba.", "done": True})
    api.login(team["ana"])
    assert api.get(f"/my/patients/{pid}").status_code == 404  # sem plantão nem convite
    assert api.get(f"/patients/{pid}/profile").status_code == 404
    # Convidada (convocação pendente): já vê o perfil, mas não o endereço.
    from tests.test_whatsapp import extra_shift
    from datetime import timedelta
    api.login(agency["admin_id"])
    sid = extra_shift(api, pid, timedelta(days=2))
    db.query("UPDATE shifts SET status = 'offered', caregiver_id = %s WHERE id = %s", (team["ana"], sid))
    db.query("INSERT INTO shift_offers (shift_id, caregiver_id, channel, expires_at) VALUES (%s, %s, 'app', now() + interval '1 day')",
             (sid, team["ana"]))
    api.login(team["ana"])
    r = api.get(f"/my/patients/{pid}")
    assert r.status_code == 200 and r.json["card"]["bio"] == "Adora samba." and r.json["address"] is None, r.json
    assert api.get("/my/today").json["offers"][0]["patient_id"] == pid
    # Plantão confirmado: vê o endereço e o próximo plantão com o idoso.
    db.query("UPDATE shifts SET status = 'confirmed', caregiver_id = %s WHERE id = %s", (team["ana"], sid))
    r = api.get(f"/my/patients/{pid}").json
    assert r["address"] and r["next_with_me"] and isinstance(r["tasks"], list)
    assert "phone" not in r["card"]

    # A família vê a tela do profissional com o que combina; outro profissional não.
    db.query("UPDATE caregivers SET profile = '{\"especialidades\": [\"alzheimer\"]}' WHERE user_id = %s", (team["ana"],))
    api.login(rita)
    f = api.get(f"/family/caregivers/{team['ana']}").json
    assert f["card"]["name"] == "Ana Souza" and f["with"][0]["matches"] == ["Alzheimer e demência"] and f["with"][0]["next_at"]
    api.login(agency["admin_id"])
    other = api.post("/caregivers", {"name": "Zé Lima", "phone": "+5511988887777", "category": "cuidador"}).json["id"]
    api.login(rita)
    assert api.get(f"/family/caregivers/{other}").status_code == 404
