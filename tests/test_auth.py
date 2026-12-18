"""Gancho do login Google: primeiro admin, vínculo de conta convidada e recusa de desconhecidos."""
from homecare.auth import on_google_login


def login(app, profile):
    with app.test_request_context("/auth/google/callback"):
        from flask import session
        result = on_google_login(profile)
        return result, dict(session)


def test_bootstrap_admin_from_env(app, db, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "dono@example.com")
    result, sess = login(app, {"sub": "g-1", "email": "dono@example.com", "name": "Dono"})
    assert result is None and sess["uid"]
    user = db.query("SELECT role, status, google_sub FROM users WHERE id = %s", (sess["uid"],))[0]
    assert user == {"role": "admin", "status": "active", "google_sub": "g-1"}
    # Segundo login: mesma conta, sem criar outra empresa.
    _, sess2 = login(app, {"sub": "g-1", "email": "dono@example.com", "name": "Dono"})
    assert sess2["uid"] == sess["uid"]
    assert db.query("SELECT count(*) AS n FROM agencies")[0]["n"] == 1


def test_invited_staff_is_linked_on_first_login(app, db, agency, monkeypatch):
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    uid = db.query("INSERT INTO users (agency_id, role, name, email) VALUES (%s, 'coordinator', 'Caio', "
                   "'caio@example.com') RETURNING id", (agency["id"],))[0]["id"]
    result, sess = login(app, {"sub": "g-2", "email": "caio@example.com", "name": "Caio"})
    assert result is None and sess["uid"] == uid
    assert db.query("SELECT status FROM users WHERE id = %s", (uid,))[0]["status"] == "active"


def test_unknown_or_disabled_account_is_refused(app, db, agency, monkeypatch):
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    result, sess = login(app, {"sub": "g-3", "email": "estranho@example.com", "name": "X"})
    assert result.status_code == 302 and "sem-conta" in result.location and "uid" not in sess
    db.query("INSERT INTO users (agency_id, role, name, email, status) VALUES (%s, 'coordinator', 'D', "
             "'d@example.com', 'disabled')", (agency["id"],))
    result, sess = login(app, {"sub": "g-4", "email": "d@example.com", "name": "D"})
    assert "desativada" in result.location and "uid" not in sess
