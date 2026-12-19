"""Domínio próprio: tudo vai para CANONICAL_HOST, menos webhooks e /healthz."""
from __future__ import annotations


def test_canonical_host_redirect(monkeypatch, db):
    monkeypatch.setenv("CANONICAL_HOST", "somoseca.com")
    from homecare import create_app
    c = create_app({"TESTING": True, "SECRET_KEY": "t"}).test_client()
    r = c.get("/entrar?x=1", base_url="https://eca-homecare-24ce7dd6a7a4.herokuapp.com")
    assert r.status_code == 301 and r.location == "https://somoseca.com/entrar?x=1"
    r = c.get("/painel", base_url="https://www.somoseca.com")
    assert r.status_code == 301 and r.location == "https://somoseca.com/painel"
    assert c.post("/api/v1/x", json={}, base_url="https://www.somoseca.com").status_code == 308
    assert c.get("/entrar", base_url="https://somoseca.com").status_code == 200
    r = c.post("/webhooks/asaas", json={}, base_url="https://eca-homecare-24ce7dd6a7a4.herokuapp.com")
    assert r.status_code != 301 and r.status_code != 308
