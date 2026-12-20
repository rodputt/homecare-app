"""Perfil do profissional: entrevista, foto e quem pode ver o cartão."""
from __future__ import annotations

import io
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from homecare import profile as P

from tests.test_api import make_patient

TZ = ZoneInfo("America/Sao_Paulo")


def _jpeg(w=1200, h=900, color=(200, 120, 90)) -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (w, h), color).save(out, "JPEG")
    return out.getvalue()


@pytest.fixture()
def people(api, db, agency):
    ids = {}
    for name, phone, cat in (("Ana Souza", "+5511988880001", "cuidador"), ("Lia Martins", "+5511988880002", "diarista"),
                             ("Bruno Lima", "+5511988880003", "cuidador")):
        ids[name.split()[0].lower()] = api.post("/caregivers", {"name": name, "phone": phone, "category": cat}).json["id"]
    db.query("UPDATE users SET status = 'active' WHERE role = 'caregiver'")
    return ids


# ------------------------------------------------------------------------------------------ regras puras

def test_questions_follow_the_service_line():
    care = [q["id"] for q in P.questions_for("care")]
    cleaning = [q["id"] for q in P.questions_for("cleaning")]
    assert care[0] == cleaning[0] == "foto" and care[-1] == cleaning[-1] == "bio"
    assert "especialidades" in care and "especialidades" not in cleaning
    assert "servicos" in cleaning and "produtos" in cleaning and "servicos" not in care
    extras = next(q for q in P.questions_for("cleaning") if q["id"] == "extras")
    assert "pernoite" not in [o["value"] for o in extras["options"]]


def test_suggested_bio_uses_the_answers():
    bio = P.suggest_bio("Ana Souza", "care", {"experiencia": "5-10", "especialidades": ["alzheimer", "acamado"],
                                              "jeito": ["paciencia", "carinho"]})
    assert bio.startswith("Oi, eu sou Ana.")
    assert "há 5 a 10 anos" in bio and "Alzheimer e demência e pessoa acamada" in bio and "paciência e carinho" in bio
    assert len(bio) <= 400


# ------------------------------------------------------------------------------------------ API

def test_interview_saves_step_by_step_and_finishes(api, people):
    api.login(people["ana"])
    r = api.get("/my/profile")
    assert r.status_code == 200 and r.json["done"] is False and r.json["line"] == "care"
    assert r.json["questions"][0]["kind"] == "photo"

    assert api.put("/my/profile", {"answers": {"experiencia": "5-10"}}).status_code == 200
    r = api.put("/my/profile", {"answers": {"especialidades": ["parkinson", "alzheimer", "alzheimer"]}})
    assert r.json["answers"] == {"experiencia": "5-10", "especialidades": ["alzheimer", "parkinson"]}  # ordem do catálogo
    assert "Alzheimer e demência e Parkinson" in r.json["suggested_bio"]

    r = api.put("/my/profile", {"answers": {"jeito": ["calma", "alegria", "carinho", "capricho"]}})
    assert r.status_code == 422 and "jeito" in r.json["fields"]
    r = api.put("/my/profile", {"answers": {"servicos": ["pesada"]}})  # pergunta da limpeza
    assert r.status_code == 422
    r = api.put("/my/profile", {"answers": {"experiencia": "100 anos"}})
    assert r.status_code == 422

    r = api.put("/my/profile", {"answers": {"extras": ["nao_fuma", "carro"], "especialidades": None},
                                "bio": "Sou a Ana.", "done": True})
    assert r.json["done"] is True and "especialidades" not in r.json["answers"]
    card = r.json["card"]
    assert card["bio"] == "Sou a Ana."
    assert {"label": "Não fuma", "icon": "nosmoke"} in card["badges"]
    assert card["facts"][0]["text"] == "5 a 10 anos de experiência"


def test_interview_opens_by_itself_only_when_it_may(api, db, agency, people):
    from homecare.nativo import review_email
    pid = make_patient(api, "Dona Lúcia")
    api.login(people["ana"])
    assert api.get("/my/profile").json["ask"] is True
    # Com um plantão em andamento, não atrapalha; depois do check-out, volta a perguntar.
    now = datetime.now(TZ)
    sid = db.query("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category, caregiver_id, status) "
                   "VALUES (%s, %s, %s, %s, 'cuidador', %s, 'in_progress') RETURNING id",
                   (agency["id"], pid, now, now + timedelta(hours=4), people["ana"]))[0]["id"]
    assert api.get("/my/profile").json["ask"] is False
    db.query("UPDATE shifts SET status = 'completed' WHERE id = %s", (sid,))
    assert api.get("/my/profile").json["ask"] is True
    # Conta da revisão das lojas: nunca abre sozinha.
    db.query("UPDATE users SET email = %s WHERE id = %s", (review_email(), people["ana"]))
    r = api.get("/my/profile").json
    assert r["ask"] is False and r["done"] is False
    # Perfil completo: não pergunta mais.
    api.login(people["bruno"])
    api.put("/my/profile", {"done": True})
    assert api.get("/my/profile").json["ask"] is False


def test_photo_is_square_small_and_without_metadata(api, people):
    api.login(people["ana"])
    r = api.c.post("/api/v1/my/profile/photo", data={"photo": (io.BytesIO(_jpeg()), "eu.jpg")},
                   content_type="multipart/form-data", headers={"Origin": "http://localhost"})
    assert r.status_code == 201, r.json
    url = r.json["photo_url"]
    assert url.startswith(f"/api/v1/caregivers/{people['ana']}/photo?v=")
    img = api.c.get(url)
    assert img.status_code == 200 and img.mimetype == "image/jpeg"
    from PIL import Image
    pic = Image.open(io.BytesIO(img.data))
    assert pic.size == (P.PHOTO_SIDE, P.PHOTO_SIDE) and not pic.getexif()

    bad = api.c.post("/api/v1/my/profile/photo", data={"photo": (io.BytesIO(b"<?php echo 1;"), "eu.jpg")},
                     content_type="multipart/form-data", headers={"Origin": "http://localhost"})
    assert bad.status_code == 415
    assert api.c.delete("/api/v1/my/profile/photo", json={}, headers={"Origin": "http://localhost"}).json["photo_url"] is None


def test_who_can_see_the_profile(api, db, agency, people):
    # A equipe vê, com o cartão junto da lista de profissionais.
    rows = api.get("/caregivers").json
    assert all("profile_card" in r and "photo_url" in r for r in rows)
    assert api.get(f"/caregivers/{people['lia']}/profile").json["line"] == "cleaning"

    # Outro profissional não vê.
    api.login(people["bruno"])
    assert api.get(f"/caregivers/{people['ana']}/profile").status_code == 404

    # A família só vê quem cuida do idoso dela.
    api.login(agency["admin_id"])
    pid = make_patient(api, "Dona Lúcia")
    rita = db.query("INSERT INTO users (agency_id, role, name, email, status) VALUES (%s, 'family', 'Rita', "
                    "'rita@example.com', 'active') RETURNING id", (agency["id"],))[0]["id"]
    db.query("INSERT INTO patient_contacts (patient_id, user_id, name) VALUES (%s, %s, 'Rita')", (pid, rita))
    starts = datetime.now(TZ).replace(hour=8, minute=0, second=0, microsecond=0) + timedelta(days=1)
    db.query("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category, caregiver_id, status) "
             "VALUES (%s, %s, %s, %s, 'cuidador', %s, 'confirmed')", (agency["id"], pid, starts, starts + timedelta(hours=4),
                                                                      people["ana"]))
    api.login(rita)
    assert api.get(f"/caregivers/{people['ana']}/profile").status_code == 200
    assert api.get(f"/caregivers/{people['bruno']}/profile").status_code == 404
    assert api.get(f"/caregivers/{people['bruno']}/photo").status_code == 404
    team = api.get("/family/overview").json["patients"][0]["week"]["team"]
    assert team in ([], [{"id": people["ana"], "name": "Ana Souza", "category": "cuidador", "photo_url": None,
                          "has_profile": False}])


def test_admin_can_ask_to_redo(api, agency, people):
    api.login(people["ana"])
    api.put("/my/profile", {"answers": {"experiencia": "1-3"}, "done": True})
    api.login(agency["admin_id"])
    r = api.post(f"/caregivers/{people['ana']}/profile/reopen")
    assert r.status_code == 200 and r.json["done"] is False
    api.login(people["ana"])
    assert api.get("/my/profile").json["answers"] == {"experiencia": "1-3"}
