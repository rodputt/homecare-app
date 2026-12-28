"""Store reviewer security: same host and app, distinct database schema and providers."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from homecare import create_app, play_review, asaas, geo, mail, whatsapp, claudia, transcribe
from heroku_app import Database, get_db
from s3_uploads import get_storage

ROOT = Path(__file__).resolve().parents[1]
ANDROID = {"User-Agent": "Mozilla/5.0 EcaApp-Android/1.0.1"}
CAREGIVER_CODE = "TESTCAREGIVERCODE000000000001"
FAMILY_CODE = "TESTFAMILYCODE000000000000002"
STAFF_CODE = "TESTSTAFFCODE0000000000000003"
CLEANER_CODE = "TESTCLEANERCODE00000000000004"
CLIENT_CODE = "TESTCLIENTCODE000000000000005"


def test_google_review_isolated(db, agency, monkeypatch):
    # Public rows intentionally resemble production, including colliding user IDs.
    db.query("INSERT INTO patients (agency_id, name, status) VALUES (%s, 'OPERATING SENTINEL', 'active')", (agency["id"],))
    before = db.query("SELECT id, name FROM patients")
    subprocess.run([sys.executable, str(ROOT / "scripts/prepare_play_review.py"), "--apply"],
                   cwd=ROOT, env=os.environ.copy(), check=True)
    for key, code in [("PLAY_REVIEW_CAREGIVER_CODE", CAREGIVER_CODE), ("PLAY_REVIEW_FAMILY_CODE", FAMILY_CODE),
                      ("PLAY_REVIEW_STAFF_CODE", STAFF_CODE), ("PLAY_REVIEW_CLEANER_CODE", CLEANER_CODE),
                      ("PLAY_REVIEW_CLIENT_CODE", CLIENT_CODE)]:
        monkeypatch.setenv(key, code)
    # Exercise provider guards even with configured keys.
    for key in ("ASAAS_API_KEY", "WA_TOKEN", "WA_PHONE_ID", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(key, "test-only-invalid")
    monkeypatch.setenv("GEOCODER", "nominatim")
    monkeypatch.setenv("DEMO_MODE", "0")
    app = create_app({"TESTING": True, "SECRET_KEY": "test", "S3_BACKEND": "memory",
                      "PLAY_REVIEW_ENABLED": True})
    for code, path, role in [(CAREGIVER_CODE, "/app", "caregiver"),
                             (FAMILY_CODE, "/familia", "family"), (STAFF_CODE, "/painel", "admin"),
                             (CLEANER_CODE, "/app", "caregiver"), (CLIENT_CODE, "/familia", "family")]:
        c = app.test_client()
        assert c.post("/app/revisao", json={"code": code}, headers=ANDROID).json["next"] == path
        assert c.get(path, headers=ANDROID).status_code == 200
        assert c.get("/app/abas", headers=ANDROID).json["role"] == role
        with c.session_transaction() as s:
            assert s[play_review.FLAG] is True
        with app.test_request_context("/"):
            from flask import session
            session[play_review.FLAG] = True
            assert get_db().query("SELECT current_schema() schema")[0]["schema"] == play_review.SCHEMA
            assert get_db().query("SELECT count(*) n FROM patients WHERE name='OPERATING SENTINEL'")[0]["n"] == 0
            assert not asaas.configured() and not geo.enabled() and not mail.available()
            assert not whatsapp.configured() and not claudia.enabled() and not transcribe.configured()
            assert get_storage() is app.extensions["eca_play_review_storage"]
        # No path into production OAuth, OTP, or webhook while in review.
        assert c.post("/auth/code/request", json={"destination": "test@example.com"}).status_code == 403
        assert c.get("/auth/google").status_code == 403
        if role == "caregiver":
            today = c.get("/api/v1/my/today").json
            assert today["current"]
            assert "OPERATING SENTINEL" not in str(today)
            assert today["current"]["required_category"] == ("diarista" if code == CLEANER_CODE else "cuidador")
        if role == "admin":
            r = c.get("/api/v1/patients")
            assert r.status_code == 200 and "OPERATING SENTINEL" not in r.get_data(as_text=True)
        c.post("/logout")
        assert c.get("/app/abas").json["role"] is None
    assert db.query("SELECT id, name FROM patients") == before
    assert app.test_client().post("/app/revisao", json={"code": "wrong"}, headers=ANDROID).status_code == 403
    app.extensions["eca_play_review_db"].close()


def test_review_cookie_never_falls_back_to_public(db, agency):
    app = create_app({"TESTING": True, "SECRET_KEY": "test", "S3_BACKEND": "memory",
                      "PLAY_REVIEW_ENABLED": False})
    c = app.test_client()
    with c.session_transaction() as s:
        s["uid"] = agency["admin_id"]
        s[play_review.FLAG] = True
    assert c.get("/app/abas").status_code == 503
    c.post("/logout")
    assert c.get("/app/abas").json["role"] is None
