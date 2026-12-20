"""App nativo: páginas exigidas pelas lojas, modo app, entrada da revisão e exclusão da conta."""
from __future__ import annotations

from datetime import timedelta

import pytest

from tests.test_whatsapp import ANA, extra_shift, now, team  # noqa: F401  (fixture)

APP_UA = {"User-Agent": "Mozilla/5.0 (iPhone) Mobile/15E148 EcaApp-iOS/1.0.0"}


def test_store_pages_are_public(app, db):
    c = app.test_client()
    for path, words in (("/privacidade", "LGPD"), ("/termos", "SAMU"), ("/suporte", "AJUDA")):
        r = c.get(path)
        assert r.status_code == 200, path
        assert words in r.get_data(as_text=True)
    assert c.get("/conta").location.endswith("/entrar")


def test_app_mode_hides_google_demo_and_web_tabbar(app, db, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    c = app.test_client()
    web = c.get("/entrar").get_data(as_text=True)
    assert "demo-box" in web and "review-form" not in web and "nativo.js" not in web
    native = c.get("/entrar", headers=APP_UA).get_data(as_text=True)
    assert "demo-box" not in native and "review-form" in native
    assert "hc-nativo" in native and "nativo.js" in native and "nativo.css" in native
    android = c.get("/entrar", headers={"User-Agent": "Mozilla/5.0 (Linux; Android 15) wv EcaApp-Android/1.0.0"})
    assert "review-form" in android.get_data(as_text=True)


def test_review_sign_in_opens_demo_caregiver_with_shift_now(app, api, db, team, monkeypatch):
    db.query("UPDATE users SET email = 'ana@homecare.test' WHERE id = %s", (team["ana"],))
    c = app.test_client()
    assert c.post("/app/revisao", json={"code": "x"}).status_code == 403          # sem REVIEW_CODE, nada abre
    monkeypatch.setenv("REVIEW_CODE", "EÇA-REVIEW-2026")
    assert c.post("/app/revisao", json={"code": "errado"}).status_code == 403
    r = c.post("/app/revisao", json={"code": "eca-review-2026"}, headers=APP_UA)  # caixa e traços não importam
    assert r.status_code == 403  # o Ç fica de fora do código normalizado: códigos só com A-Z e 0-9
    monkeypatch.setenv("REVIEW_CODE", "ECA-REVIEW-2026")
    r = c.post("/app/revisao", json={"code": "eca review 2026"}, headers=APP_UA)
    assert r.status_code == 200 and r.json["next"] == "/app"
    today = c.get("/api/v1/my/today").json
    assert today["current"] and today["current"]["status"] == "confirmed"
    # Check-in de longe (o revisor não está em São Paulo) funciona e só registra a distância.
    sid = today["current"]["id"]
    assert c.post(f"/api/v1/shifts/{sid}/check-in", json={"lat": 37.33, "lng": -122.01}).status_code == 200
    # Entrar de novo mantém o plantão em andamento.
    assert c.post("/app/revisao", json={"code": "ECA-REVIEW-2026"}).status_code == 200
    assert c.get("/api/v1/my/today").json["current"]["id"] == sid
    # Depois do check-out, a entrada seguinte traz um plantão novo, pronto para o check-in.
    assert c.post(f"/api/v1/shifts/{sid}/check-out", json={}).status_code == 200
    assert c.post("/app/revisao", json={"code": "ECA-REVIEW-2026"}).status_code == 200
    again = c.get("/api/v1/my/today").json["current"]
    assert again and again["id"] != sid and again["status"] == "confirmed"
    assert c.post(f"/api/v1/shifts/{again['id']}/check-in", json={}).status_code == 200


def test_review_sign_in_needs_the_demo_account(app, db, agency, monkeypatch):
    monkeypatch.setenv("REVIEW_CODE", "ECA-REVIEW-2026")
    assert app.test_client().post("/app/revisao", json={"code": "ECA-REVIEW-2026"}).status_code == 503


def test_caregiver_deletes_own_account(app, api, db, team):
    future = extra_shift(api, team["pid"], timedelta(days=2))
    assert api.post(f"/shifts/{future}/assign", {"caregiver_id": team["ana"], "confirmed": True,
                                                 "channel": "phone"}).status_code == 200
    c = app.test_client()
    with c.session_transaction() as s:
        s["uid"] = team["ana"]
    assert c.get("/conta").status_code == 200
    assert c.post("/conta/excluir", json={"confirm": "sim"}).status_code == 400
    r = c.post("/conta/excluir", json={"confirm": "excluir"})
    assert r.status_code == 200 and r.json["next"] == "/entrar?excluida=1"
    u = db.query("SELECT status, phone, email FROM users WHERE id = %s", (team["ana"],))[0]
    assert u["status"] == "disabled" and u["phone"] is None and u["email"].endswith(".invalid")
    sh = db.query("SELECT status, caregiver_id FROM shifts WHERE id = %s", (future,))[0]
    assert sh == {"status": "open", "caregiver_id": None}
    assert c.get("/api/v1/my/today").status_code == 401                     # sessão encerrada
    assert "foi excluída" in c.get("/entrar?excluida=1").get_data(as_text=True)


def test_staff_cannot_self_delete(api):
    assert api.c.post("/conta/excluir", json={"confirm": "EXCLUIR"}).status_code == 403


def test_family_deletes_own_account(app, api, db, team, agency):
    fam = db.query("INSERT INTO users (agency_id, role, name, email, phone, status) VALUES (%s, 'family', 'Rita', "
                   "'rita@example.com', '+5511955550000', 'active') RETURNING id", (agency["id"],))[0]["id"]
    db.query("INSERT INTO patient_contacts (patient_id, user_id, name, phone, receives_daily_summary) "
             "VALUES (%s, %s, 'Rita', '+5511955550000', true)", (team["pid"], fam))
    c = app.test_client()
    with c.session_transaction() as s:
        s["uid"] = fam
    assert c.post("/conta/excluir", json={"confirm": "EXCLUIR"}).status_code == 200
    pc = db.query("SELECT user_id, phone, receives_daily_summary FROM patient_contacts WHERE patient_id = %s",
                  (team["pid"],))[0]
    assert pc == {"user_id": None, "phone": None, "receives_daily_summary": False}
    assert db.query("SELECT name FROM users WHERE id = %s", (fam,))[0]["name"] == "Conta excluída"


@pytest.mark.parametrize("path", ["/privacidade", "/termos", "/suporte"])
def test_store_pages_in_app_mode(app, db, path):
    html = app.test_client().get(path, headers=APP_UA).get_data(as_text=True)
    assert "hc-nativo" in html and "hc-doc-logo" not in html


@pytest.mark.parametrize("agent,shown", [
    ("EcaApp-iOS/1.0.0", False), ("EcaApp-Android/1.0.0", False), ("EcaApp-iOS/1.0", False), ("EcaApp-iOS/x", False),
    ("EcaApp-iOS/1.0.1", True), ("EcaApp-Android/1.0.1", True), ("EcaApp-iOS/1.1", True), ("EcaApp-iOS/1.0.10", True),
])
def test_demo_accounts_in_the_app_only_from_1_0_1(app, db, monkeypatch, agent, shown):
    c = app.test_client()
    page = lambda: c.get("/entrar", headers={"User-Agent": f"Mozilla/5.0 Mobile {agent}"}).get_data(as_text=True)  # noqa: E731
    monkeypatch.setenv("DEMO_MODE", "0")
    assert "demo-box" not in page() and "review-form" in page()
    monkeypatch.setenv("DEMO_MODE", "1")
    assert ("demo-box" in page()) is shown and "review-form" in page()
