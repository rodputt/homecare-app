"""Contas de teste dentro do app: só aparecem para quem digitou o DEMO_CODE, nunca para o revisor da loja."""
from __future__ import annotations

import pytest

from tests.test_whatsapp import team  # noqa: F401  (fixture)

UA = {"User-Agent": "Mozilla/5.0 (iPhone) Mobile/15E148 EcaApp-iOS/1.0.0"}
CODE = "ECA-ABCD-2345-WXYZ"


@pytest.fixture()
def demo(db, team, monkeypatch):  # noqa: F811
    db.query("UPDATE users SET email = 'ana@homecare.test' WHERE id = %s", (team["ana"],))
    monkeypatch.setenv("REVIEW_CODE", "ECA-REVIEW-2026")
    monkeypatch.setenv("DEMO_CODE", CODE)
    return team["ana"]


def _list_shown(c) -> bool:
    return "demo-box" in c.get("/entrar", headers=UA).get_data(as_text=True)


def test_demo_code_opens_the_list_and_survives_switching_accounts(app, demo, monkeypatch):
    c = app.test_client()
    assert not _list_shown(c) and c.get("/entrar/demo", headers=UA).status_code == 404
    assert c.post("/app/revisao", json={"code": "ECA-ABCD-2345-WXYY"}, headers=UA).status_code == 403
    r = c.post("/app/revisao", json={"code": "eca abcd 2345 wxyz"}, headers=UA)
    assert r.status_code == 200 and r.json["next"] == "/entrar" and "HttpOnly" in r.headers["Set-Cookie"]
    assert CODE not in r.headers["Set-Cookie"]
    for _ in range(2):  # entra, sai e a lista continua lá para a próxima conta
        assert _list_shown(c)
        assert [u["id"] for u in c.get("/entrar/demo").json] == [demo]
        assert c.post(f"/entrar/demo/{demo}", json={}).json["next"] == "/app"
        assert c.get("/app", headers=UA).status_code == 200
        c.post("/logout")
        assert c.get("/app").status_code == 302
    monkeypatch.setenv("DEMO_CODE", "ECA-OUTRO-CODIGO-99")   # trocar o código cancela quem já entrou
    assert not _list_shown(c) and c.post(f"/entrar/demo/{demo}", json={}).status_code == 404


def test_reviewer_and_public_never_see_the_list(app, demo, monkeypatch):
    c = app.test_client()
    assert c.post("/app/revisao", json={"code": "ECA-REVIEW-2026"}, headers=UA).json["next"] == "/app"
    c.post("/logout")
    assert not _list_shown(c) and c.get("/entrar/demo").status_code == 404
    # Um cookie inventado não abre; o modo demonstração do site também não mostra a lista no app.
    c.set_cookie("eca_demo", "x" * 64)
    monkeypatch.setenv("DEMO_MODE", "1")
    assert not _list_shown(c)
    assert "demo-box" in c.get("/entrar").get_data(as_text=True)


@pytest.mark.parametrize("bad", ["", "ECA-CURTO", "eca review 2026"])
def test_missing_short_or_repeated_code_changes_nothing(app, demo, monkeypatch, bad):
    monkeypatch.setenv("DEMO_CODE", bad)
    c = app.test_client()
    r = c.post("/app/revisao", json={"code": bad or "x"}, headers=UA)
    assert (r.status_code, (r.json or {}).get("next")) == ((200, "/app") if "review" in bad else (403, None))
    assert not _list_shown(c)


def test_only_test_accounts_open(app, db, demo, team):  # noqa: F811
    c = app.test_client()
    c.post("/app/revisao", json={"code": CODE}, headers=UA)
    other = db.query("SELECT id FROM users WHERE email IS NULL OR email NOT LIKE '%%@homecare.test' LIMIT 1", ())[0]["id"]
    assert c.post(f"/entrar/demo/{other}", json={}).status_code == 404
