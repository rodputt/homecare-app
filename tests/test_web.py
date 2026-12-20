"""Fase 4: páginas, identidade visual, links, contas de demonstração e seed."""
from __future__ import annotations

import pytest

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_identity  # noqa: E402
from check_links import broken_links  # noqa: E402


def test_identity_has_no_errors():
    tokens = check_identity.load_tokens(ROOT / "homecare/static/brand/tokens.json")
    errors = [str(f) for f in check_identity.check(ROOT, tokens) if f.level == "error"]
    assert errors == [], "\n".join(errors)


def test_pages_redirect_by_role(app, api, db, agency):
    anon = app.test_client()
    landing = anon.get("/")
    assert landing.status_code == 200 and "A casa continua sua." in landing.get_data(as_text=True)
    assert anon.get("/", headers={"User-Agent": "Mozilla/5.0 EcaApp-iOS/1.0.0"}).location.endswith("/entrar")
    assert anon.get("/painel").location.endswith("/entrar")
    r = anon.get("/entrar")
    assert r.status_code == 200 and "Receber código" in r.get_data(as_text=True)
    assert "script-src 'self'" in r.headers["Content-Security-Policy"]
    assert api.c.get("/").location.endswith("/painel")
    assert api.c.get("/app").location.endswith("/painel")
    cid = api.post("/caregivers", {"name": "Ana", "phone": "+5511988880001", "category": "cuidador"}).json["id"]
    db.query("UPDATE users SET status = 'active' WHERE id = %s", (cid,))
    api.login(cid)
    assert api.c.get("/").location.endswith("/app")
    assert api.c.get("/painel").location.endswith("/app")
    assert api.c.get("/app").status_code == 200


def test_no_broken_links(app, api):
    problems = []
    for path in ("/entrar", "/painel", "/convite/x"):
        html = api.c.get(path).get_data(as_text=True)
        problems += broken_links(app, path, html)
    problems = [p for p in problems if "href=#/" not in p]  # rotas do painel são do JavaScript (#/agenda...)
    assert problems == [], "\n".join(problems)


def test_demo_login_only_in_demo_mode_and_test_accounts(app, db, agency):
    c = app.test_client()
    assert c.get("/entrar/demo").status_code == 404
    app.config["DEMO_MODE"] = True
    demo = db.query("INSERT INTO users (agency_id, role, name, email, status) VALUES (%s, 'admin', 'Demo', "
                    "'admin@homecare.test', 'active') RETURNING id", (agency["id"],))[0]["id"]
    assert [u["id"] for u in c.get("/entrar/demo").json] == [demo]
    assert c.post(f"/entrar/demo/{agency['admin_id']}", json={}).status_code == 404  # conta real nunca
    r = c.post(f"/entrar/demo/{demo}", json={})
    assert r.status_code == 200 and r.json["next"] == "/painel"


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


def test_seed_creates_demo_data(db):
    env = {**os.environ, "DATABASE_URL": os.environ["TEST_DATABASE_URL"], "S3_BACKEND": "memory", "SECRET_KEY": "x"}
    env.pop("WA_TOKEN", None)
    out = subprocess.run([sys.executable, "seed.py"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert "Pronto" in out.stdout
    again = subprocess.run([sys.executable, "seed.py"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert "Nada a fazer" in again.stdout
    # 7 contas do cuidado + 3 da limpeza (Lia, Joana e o cliente Marcos) + 2 centrais
    assert db.query("SELECT count(*) AS n FROM users WHERE email LIKE '%%@homecare.test'")[0]["n"] == 12
    assert db.query("SELECT count(*) AS n FROM patients WHERE service_line = 'cleaning'")[0]["n"] == 2
    assert db.query("SELECT count(*) AS n FROM pay_items")[0]["n"] > 0


def test_seed_demo_phones_and_analytics(app, db):
    env = {**os.environ, "DATABASE_URL": os.environ["TEST_DATABASE_URL"], "S3_BACKEND": "memory", "SECRET_KEY": "x"}
    env.pop("WA_TOKEN", None)
    out = subprocess.run([sys.executable, "seed.py"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    env["SEED_CAREGIVER_PHONE"] = "(11) 97777-1234"
    again = subprocess.run([sys.executable, "seed.py"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert "atualizados" in again.stdout and "97777" not in again.stdout  # não imprime o número inteiro
    assert db.query("SELECT phone FROM users WHERE email = 'ana@homecare.test'")[0]["phone"] == "+5511977771234"

    from tests.conftest import Api
    admin = db.query("SELECT id FROM users WHERE email = 'admin@homecare.test'")[0]["id"]
    coord = db.query("SELECT id FROM users WHERE email = 'coordenacao@homecare.test'")[0]["id"]
    api = Api(app.test_client()).login(admin)
    r = api.get("/analytics/overview")
    assert r.status_code == 200, r.json
    d = r.json
    assert d["team"]["total"] == 6 and d["team"]["by_category"]["cuidador"] == 2
    assert d["team"]["by_category"]["diarista"] == 2
    assert sum(d["team"]["now"].values()) == 6
    assert d["patients"]["by_status"]["active"] == 5
    assert d["patients"]["active_by_line"] == {"care": 3, "cleaning": 2}
    assert d["coverage"]["total"] > 0 and 0 <= d["coverage"]["pct"] <= 100 and len(d["coverage"]["days"]) == 7
    assert d["payments"]["approved_cents"] > 0 and d["payments"]["pending_n"] > 0
    assert d["last_30_days"]["done"] > 0
    api.login(coord)
    r = api.get("/analytics/overview")
    assert r.status_code == 200 and "payments" not in r.json


def test_family_portal_shows_only_own_patient(app, api, db, agency):
    p1 = api.post("/patients", {"name": "Dona Maria"}).json["id"]
    p2 = api.post("/patients", {"name": "Seu João"}).json["id"]
    fam = db.query("INSERT INTO users (agency_id, role, name, phone, status) VALUES (%s, 'family', 'Carla', "
                   "'+5511955550001', 'active') RETURNING id", (agency["id"],))[0]["id"]
    db.query("INSERT INTO patient_contacts (patient_id, user_id, name, relation) VALUES (%s, %s, 'Carla', 'filha')", (p1, fam))
    api.login(fam)
    assert api.c.get("/").location.endswith("/familia")
    assert api.c.get("/familia").status_code == 200
    assert api.c.get("/painel").location.endswith("/familia")
    r = api.get("/family/overview")
    assert r.status_code == 200, r.json
    assert [p["name"] for p in r.json["patients"]] == ["Dona Maria"]
    assert api.get(f"/patients/{p2}").status_code == 403
    assert api.get("/analytics/overview").status_code == 403
