"""Fase 3: aprovação, fechamento, exportação, repasse (manual e Asaas), webhook do Asaas e contestações."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tests.test_whatsapp import extra_shift, outbox, team  # noqa: F401  (team é fixture)


def done_shift(api, db, team, hours_ago=6, hours=4):
    sid = extra_shift(api, team["pid"], timedelta(hours=-hours_ago), hours=hours)
    db.query("UPDATE shifts SET caregiver_id = %s, status = 'in_progress' WHERE id = %s", (team["ana"], sid))
    from heroku_app import get_db
    from homecare.payroll import create_pay_item
    db.query("UPDATE shifts SET status = 'completed' WHERE id = %s", (sid,))
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM shifts WHERE id = %s", (sid,))
        create_pay_item(cur, cur.fetchone())
    return sid


def period_now(api):
    today = datetime.now(timezone.utc).date()
    r = api.post("/pay-periods", {"starts_on": (today - timedelta(days=10)).isoformat(),
                                  "ends_on": (today + timedelta(days=1)).isoformat()})
    assert r.status_code == 201, r.json
    return r.json["id"]


@pytest.fixture()
def paid_ready(api, app, db, team):
    with app.app_context():
        s1 = done_shift(api, db, team, hours_ago=30)
        s2 = done_shift(api, db, team, hours_ago=6)
    items = api.get("/pay-items?status=pending").json
    assert len(items) == 2
    assert api.post("/pay-items/approve", {"ids": [i["id"] for i in items]}).json["approved"] == 2
    assert api.get(f"/shifts/{s1}").json["status"] == "approved"
    pid = period_now(api)
    r = api.post(f"/pay-periods/{pid}/close")
    assert r.json["items_included"] == 2 and r.json["items_left_out"] == 0
    return {"period": pid, "shifts": [s1, s2]}


def test_close_export_and_manual_payout(api, db, team, paid_ready):
    pid = paid_ready["period"]
    csv = api.c.get(f"/api/v1/pay-periods/{pid}/export")
    assert csv.status_code == 200 and "Ana Souza;" in csv.data.decode() and "272,22" in csv.data.decode()
    detail = api.get(f"/pay-periods/{pid}").json
    assert detail["caregivers"][0]["total_cents"] == 27222
    r = api.post(f"/pay-periods/{pid}/payouts", {"payouts": [{"caregiver_id": team["ana"], "net_cents": 25000}]})
    assert r.status_code == 201 and r.json[0]["method"] == "manual"
    oid = r.json[0]["id"]
    assert api.post(f"/pay-periods/{pid}/payouts", {"payouts": [{"caregiver_id": team["ana"],
                                                                   "net_cents": 1}]}).status_code == 409
    assert api.post(f"/payouts/{oid}/send").status_code == 409  # sem Asaas
    r = api.post(f"/payouts/{oid}/mark-paid", {"reference": "E2E123"})
    assert r.status_code == 200 and r.json["status"] == "done"
    assert {i["status"] for i in api.get(f"/pay-items?period_id={pid}").json} == {"paid"}
    assert api.get(f"/shifts/{paid_ready['shifts'][0]}").json["status"] == "paid"
    msg = outbox(db, kind="pay_update")[-1]["params"]["text"]
    assert msg.startswith("Pagamento de R$ 250,00")
    api.login(team["ana"])
    st = api.get("/my/statement").json
    assert st["totals"] == {"paid": 27222} and st["payouts"][0]["net_cents"] == 25000
    assert api.get(f"/pay-periods/{pid}").status_code == 403


class FakeSession:
    def __init__(self, status=200, data=None, exc=None):
        self.status, self.data, self.exc, self.calls = status, data or {}, exc, []

    def post(self, url, **kw):
        self.calls.append((url, kw))
        if self.exc:
            raise self.exc

        class R:
            status_code = self.status
            content = b"x"
            def json(_):  # noqa: N805
                return self.data
        return R()


def test_asaas_pix_payout_and_webhook(api, app, db, team, paid_ready, monkeypatch):
    import requests

    from homecare import asaas
    monkeypatch.setenv("ASAAS_API_KEY", "test-key")
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh-token")
    assert api.patch(f"/caregivers/{team['ana']}", {"pix_key": "ana@pix.com", "pix_key_type": "EMAIL"}).status_code == 200
    assert api.patch(f"/caregivers/{team['ana']}", {"pix_key": "x"}).status_code == 422
    pid = paid_ready["period"]
    oid = api.post(f"/pay-periods/{pid}/payouts", {"payouts": [{"caregiver_id": team["ana"], "net_cents": 25000}]}).json[0]["id"]

    fake = FakeSession(data={"id": "tra_1", "status": "PENDING"})
    monkeypatch.setattr(asaas, "requests", _mod(fake))
    r = api.post(f"/payouts/{oid}/send")
    assert r.status_code == 200 and r.json["status"] == "processing" and r.json["provider_id"] == "tra_1"
    url, kw = fake.calls[0]
    assert url.endswith("/transfers") and kw["json"]["value"] == 250.0 and kw["json"]["pixAddressKeyType"] == "EMAIL"
    assert kw["headers"]["access_token"] == "test-key"
    assert api.post(f"/payouts/{oid}/send").status_code == 409  # nunca envia duas vezes

    c = app.test_client()
    event = {"id": "evt_1", "event": "TRANSFER_DONE",
             "transfer": {"id": "tra_1", "status": "DONE", "transactionReceiptUrl": "https://asaas/recibo"}}
    assert c.post("/webhooks/asaas", json=event).status_code == 401
    for _ in range(2):
        assert c.post("/webhooks/asaas", json=event, headers={"asaas-access-token": "wh-token"}).status_code == 200
    p = db.query("SELECT * FROM payouts WHERE id = %s", (oid,))[0]
    assert p["status"] == "done" and p["receipt_url"] == "https://asaas/recibo"
    assert len(outbox(db, kind="pay_update")) == 1


def test_asaas_errors(api, db, team, paid_ready, monkeypatch):
    import requests

    from homecare import asaas
    monkeypatch.setenv("ASAAS_API_KEY", "k")
    api.patch(f"/caregivers/{team['ana']}", {"pix_key": "12345678900", "pix_key_type": "CPF"})
    pid = paid_ready["period"]
    oid = api.post(f"/pay-periods/{pid}/payouts", {"payouts": [{"caregiver_id": team["ana"], "net_cents": 100}]}).json[0]["id"]
    bad = FakeSession(status=400, data={"errors": [{"description": "Chave Pix inválida"}]})
    monkeypatch.setattr(asaas, "requests", _mod(bad))
    r = api.post(f"/payouts/{oid}/send")
    assert r.status_code == 502 and "Chave Pix inválida" in r.json["error"]
    assert db.query("SELECT status FROM payouts WHERE id = %s", (oid,))[0]["status"] == "failed"
    # itens liberados: dá para criar outro pagamento
    oid2 = api.post(f"/pay-periods/{pid}/payouts", {"payouts": [{"caregiver_id": team["ana"], "net_cents": 100}]}).json[0]["id"]
    timeout = FakeSession(exc=requests.Timeout())
    monkeypatch.setattr(asaas, "requests", _mod(timeout))
    r = api.post(f"/payouts/{oid2}/send")
    assert r.status_code == 502 and "confira no painel" in r.json["error"]
    assert db.query("SELECT status FROM payouts WHERE id = %s", (oid2,))[0]["status"] == "unknown"
    assert api.post(f"/payouts/{oid2}/mark-paid", {"reference": "conferido no Asaas"}).json["status"] == "done"


def test_dispute_accepted_corrects_item(api, app, db, team):
    with app.app_context():
        sid = done_shift(api, db, team)
    api.login(team["ana"])
    r = api.post("/disputes", {"shift_id": sid, "reason": "Fiquei 1h a mais esperando a filha chegar"})
    assert r.status_code == 201
    did = r.json["id"]
    api.login(1)
    assert api.get("/disputes?open=1").json[0]["id"] == did
    r = api.post(f"/disputes/{did}/resolve", {"accepted": True, "minutes": 300, "resolution": "Confirmado com a família"})
    assert r.status_code == 200 and r.json["status"] == "accepted"
    items = db.query("SELECT status, minutes, total_cents, corrects_item_id FROM pay_items ORDER BY id")
    assert [i["status"] for i in items] == ["void", "pending"] and items[1]["minutes"] == 300
    assert items[1]["total_cents"] == 17014  # 5h a R$ 25 com encargos do intermitente
    assert "contestação foi aceita" in outbox(db, kind="pay_update")[-1]["params"]["text"]


def _mod(fake):
    import requests

    class M:
        RequestException = requests.RequestException
        post = staticmethod(fake.post)
    return M
