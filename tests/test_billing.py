"""Cobrança das famílias: horas realizadas viram fatura, fatura vira cobrança no Asaas, webhook dá baixa."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from tests.test_whatsapp import extra_shift, outbox, team  # noqa: F401  (team é fixture)

CPF = "529.982.247-25"  # CPF de teste com dígitos válidos
PAYER_PHONE = "+5511977770001"


def worked(api, db, team, hours_ago, minutes):
    """Plantão concluído com check-in e check-out reais (minutes de trabalho)."""
    sid = extra_shift(api, team["pid"], timedelta(hours=-hours_ago), hours=4)
    db.query("UPDATE shifts SET caregiver_id = %s, status = 'completed' WHERE id = %s", (team["ana"], sid))
    start = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    db.query("INSERT INTO attendances (shift_id, check_in_at, check_out_at, method) VALUES (%s, %s, %s, 'admin')",
             (sid, start, start + timedelta(minutes=minutes)))
    return sid


def period():
    today = datetime.now(timezone.utc).date()
    return {"starts_on": (today - timedelta(days=5)).isoformat(), "ends_on": (today + timedelta(days=1)).isoformat(),
            "due_date": (today + timedelta(days=7)).isoformat()}


@pytest.fixture()
def billable(api, db, team):
    assert api.patch(f"/patients/{team['pid']}", {"billing_hourly_cents": 4500}).status_code == 200
    r = api.post(f"/patients/{team['pid']}/contacts", {"name": "Rita Lima", "phone": PAYER_PHONE, "relation": "filha",
                                                       "cpf_cnpj": CPF, "email": "rita@example.com", "is_payer": True})
    assert r.status_code == 201, r.json
    s1, s2 = worked(api, db, team, 30, 240), worked(api, db, team, 8, 270)
    return {"contact": r.json["id"], "shifts": [s1, s2]}


def drafts(api):
    r = api.post("/invoices", period())
    assert r.status_code == 201, r.json
    return r.json


def test_cpf_validation_and_one_payer(api, team):
    from homecare.billing import valid_cpf_cnpj
    assert valid_cpf_cnpj(CPF) and valid_cpf_cnpj("11.222.333/0001-81")
    assert not valid_cpf_cnpj("529.982.247-24") and not valid_cpf_cnpj("111.111.111-11") and not valid_cpf_cnpj("123")
    pid = team["pid"]
    bad = api.post(f"/patients/{pid}/contacts", {"name": "X", "cpf_cnpj": "123.456.789-00"})
    assert bad.status_code == 422 and "cpf_cnpj" in bad.json["fields"]
    a = api.post(f"/patients/{pid}/contacts", {"name": "A", "is_payer": True, "cpf_cnpj": CPF}).json
    assert a["cpf_cnpj"] == "52998224725"
    b = api.post(f"/patients/{pid}/contacts", {"name": "B", "is_payer": True}).json
    contacts = api.get(f"/patients/{pid}").json["contacts"]
    assert [c["id"] for c in contacts if c["is_payer"]] == [b["id"]]
    assert api.patch(f"/patients/{pid}/contacts/{a['id']}", {"is_payer": True}).status_code == 200
    contacts = api.get(f"/patients/{pid}").json["contacts"]
    assert [c["id"] for c in contacts if c["is_payer"]] == [a["id"]]


def test_preview_draft_manual_issue_and_mark_paid(api, db, team, billable):
    p = period()
    prev = api.get(f"/billing/preview?start={p['starts_on']}&end={p['ends_on']}").json
    assert len(prev) == 1
    row = prev[0]
    assert (row["shifts"], row["minutes"], row["amount_cents"], row["problem"]) == (2, 510, 38250, None)  # 8,5h x R$ 45
    out = drafts(api)
    assert len(out["created"]) == 1 and out["skipped"] == []
    inv = out["created"][0]
    assert inv["status"] == "draft" and inv["amount_cents"] == 38250
    # mesmo período de novo: nada a criar; os plantões já estão faturados
    assert drafts(api)["created"] == []
    assert api.get(f"/invoices/{inv['id']}").json["items"][0]["minutes"] == 240
    assert api.post(f"/invoices/{inv['id']}/mark-paid", {"reference": "x"}).status_code == 409  # rascunho
    r = api.post(f"/invoices/{inv['id']}/issue")
    assert r.status_code == 200 and r.json["status"] == "pending" and r.json["method"] == "manual"
    msg = outbox(db, kind="invoice")
    assert len(msg) == 1 and msg[0]["phone"] == PAYER_PHONE and "R$ 382,50" in msg[0]["params"]["text"]
    r = api.post(f"/invoices/{inv['id']}/mark-paid", {"reference": "Pix recebido 18/12"})
    assert r.status_code == 200 and r.json["status"] == "paid" and r.json["paid_at"]


def test_cancel_frees_shifts(api, team, billable):
    inv = drafts(api)["created"][0]
    assert api.post(f"/invoices/{inv['id']}/cancel").status_code == 200
    again = drafts(api)["created"]
    assert len(again) == 1 and again[0]["amount_cents"] == 38250 and again[0]["id"] != inv["id"]


def test_needs_rate(api, db, team):
    worked(api, db, team, 8, 60)
    out = drafts(api)
    assert out["created"] == [] and "valor por hora" in out["skipped"][0]["reason"]


class FakeAsaas:
    """Asaas de mentira guardando clientes e cobranças, com a mesma busca por externalReference."""

    def __init__(self):
        self.customers, self.payments, self.calls, self.fail_next, self.webhooks = {}, {}, [], None, {}

    def __call__(self, method, path, *, json=None, params=None):
        from homecare.asaas import AsaasError
        self.calls.append((method, path, json, params))
        if self.fail_next:
            exc, self.fail_next = self.fail_next, None
            raise exc
        if path == "/customers" and method == "GET":
            return {"data": [c for c in self.customers.values() if c["externalReference"] == params["externalReference"]]}
        if path == "/customers":
            cid = f"cus_{len(self.customers) + 1}"
            self.customers[cid] = {"id": cid, **json}
            return self.customers[cid]
        if path == "/payments" and method == "GET":
            return {"data": [p for p in self.payments.values() if p["externalReference"] == params["externalReference"]]}
        if path == "/payments":
            pid = f"pay_{len(self.payments) + 1}"
            self.payments[pid] = {"id": pid, "status": "PENDING", "invoiceUrl": f"https://sandbox.asaas.com/i/{pid}", **json}
            return self.payments[pid]
        if path.endswith("/pixQrCode"):
            return {"payload": "00020126pix-copia-e-cola"}
        if path.startswith("/sandbox/payment/"):
            pid = path.split("/")[3]
            self.payments[pid]["status"] = "RECEIVED"
            return {**self.payments[pid], "netValue": self.payments[pid]["value"] - 1.99}
        if method == "DELETE":
            self.payments.pop(path.rsplit("/", 1)[1])
            return {"deleted": True}
        if path == "/webhooks" and method == "GET":
            return {"data": list(self.webhooks.values())}
        if path == "/webhooks":
            wid = f"wh_{len(self.webhooks) + 1}"
            self.webhooks[wid] = {"id": wid, **json}
            return self.webhooks[wid]
        if path.startswith("/webhooks/") and method == "PUT":
            wid = path.rsplit("/", 1)[1]
            self.webhooks[wid] = {"id": wid, **json}
            return self.webhooks[wid]
        if path == "/finance/balance":
            return {"balance": 123.45}
        raise AsaasError(f"rota não simulada {method} {path}")


@pytest.fixture()
def fake_asaas(monkeypatch):
    from homecare import asaas
    fake = FakeAsaas()
    monkeypatch.setenv("ASAAS_API_KEY", "test-key")
    monkeypatch.setenv("ASAAS_ENV", "sandbox")
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh-token")
    monkeypatch.setattr(asaas, "_call", fake)
    return fake


def test_asaas_issue_webhook_and_family_view(api, app, db, team, billable, fake_asaas):
    st = api.get("/billing/status").json
    assert st["connected"] and st["env"] == "sandbox" and st["balance_cents"] == 12345
    assert st["webhook_url"].endswith("/webhooks/asaas")
    inv = drafts(api)["created"][0]
    r = api.post(f"/invoices/{inv['id']}/issue")
    assert r.status_code == 200, r.json
    assert r.json["status"] == "pending" and r.json["method"] == "asaas" and r.json["provider_id"] == "pay_1"
    assert r.json["invoice_url"].endswith("pay_1") and r.json["pix_payload"].startswith("00020126")
    cus = fake_asaas.customers["cus_1"]
    assert cus["cpfCnpj"] == "52998224725" and cus["mobilePhone"] == "11977770001"
    pay = fake_asaas.payments["pay_1"]
    assert pay["value"] == 382.5 and pay["billingType"] == "UNDEFINED" and pay["externalReference"] == f"invoice:{inv['id']}"
    assert "https://sandbox.asaas.com/i/pay_1" in outbox(db, kind="invoice")[0]["params"]["text"]
    assert api.post(f"/invoices/{inv['id']}/issue").status_code == 409  # já emitida

    # a família vê a fatura com o link e o Pix (rascunhos não aparecem)
    fam = db.query("INSERT INTO users (agency_id, role, name, email, status) VALUES (%s, 'family', 'Rita', "
                   "'rita@example.com', 'active') RETURNING id", (db.query("SELECT agency_id FROM patients")[0]["agency_id"],))
    db.query("UPDATE patient_contacts SET user_id = %s WHERE id = %s", (fam[0]["id"], billable["contact"]))
    api.login(fam[0]["id"])
    mine = api.get("/family/invoices").json["invoices"]
    assert len(mine) == 1 and mine[0]["status"] == "pending" and mine[0]["invoice_url"]
    assert api.get("/invoices").status_code == 403

    c = app.test_client()
    event = {"id": "evt_p1", "event": "PAYMENT_RECEIVED",
             "payment": {"id": "pay_1", "status": "RECEIVED", "value": 382.5, "netValue": 380.51, "billingType": "PIX",
                         "externalReference": f"invoice:{inv['id']}"}}
    assert c.post("/webhooks/asaas", json=event).status_code == 401
    for _ in range(2):
        assert c.post("/webhooks/asaas", json=event, headers={"asaas-access-token": "wh-token"}).status_code == 200
    row = db.query("SELECT * FROM invoices WHERE id = %s", (inv["id"],))[0]
    assert row["status"] == "paid" and row["net_cents"] == 38051 and row["billing_type"] == "PIX" and row["paid_at"]
    late = {"id": "evt_p2", "event": "PAYMENT_OVERDUE", "payment": {"id": "pay_1", "status": "OVERDUE"}}
    c.post("/webhooks/asaas", json=late, headers={"asaas-access-token": "wh-token"})
    assert db.query("SELECT status FROM invoices WHERE id = %s", (inv["id"],))[0]["status"] == "paid"


def test_asaas_retry_does_not_duplicate_and_sandbox_simulation(api, db, team, billable, fake_asaas, monkeypatch):
    from homecare import asaas
    from homecare.asaas import AsaasError
    inv = drafts(api)["created"][0]
    # a cobrança é criada no Asaas, mas a resposta se perde (timeout): estado incerto
    real = fake_asaas.__call__
    calls = {"n": 0}

    def flaky(method, path, **kw):
        out = real(method, path, **kw)
        if method == "POST" and path == "/payments" and not calls["n"]:
            calls["n"] += 1
            raise AsaasError("sem resposta do Asaas: Timeout", uncertain=True)
        return out
    monkeypatch.setattr(asaas, "_call", flaky)
    r = api.post(f"/invoices/{inv['id']}/issue")
    assert r.status_code == 502 and "tente de novo" in r.json["error"]
    assert db.query("SELECT status FROM invoices WHERE id = %s", (inv["id"],))[0]["status"] == "unknown"
    r = api.post(f"/invoices/{inv['id']}/issue")
    assert r.status_code == 200 and r.json["provider_id"] == "pay_1"
    assert len(fake_asaas.customers) == 1 and len(fake_asaas.payments) == 1  # nada duplicado
    r = api.post(f"/invoices/{inv['id']}/simulate-payment")
    assert r.status_code == 200 and r.json["status"] == "paid" and r.json["net_cents"] == 38051
    monkeypatch.setenv("ASAAS_ENV", "production")
    assert api.post(f"/invoices/{inv['id']}/simulate-payment").status_code == 409


def test_asaas_rejects_and_cancel_deletes(api, db, team, billable, fake_asaas):
    from homecare.asaas import AsaasError
    inv = drafts(api)["created"][0]
    fake_asaas.fail_next = AsaasError("CPF/CNPJ informado é inválido")
    r = api.post(f"/invoices/{inv['id']}/issue")
    assert r.status_code == 502 and "inválido" in r.json["error"]
    assert db.query("SELECT status, error FROM invoices WHERE id = %s", (inv["id"],))[0]["status"] == "draft"
    assert api.post(f"/invoices/{inv['id']}/issue").json["provider_id"] == "pay_1"
    assert api.post(f"/invoices/{inv['id']}/cancel").status_code == 200
    assert fake_asaas.payments == {}
    assert db.query("SELECT status FROM invoices WHERE id = %s", (inv["id"],))[0]["status"] == "cancelled"


def test_issue_requires_payer_document_with_asaas(api, db, team, fake_asaas):
    api.patch(f"/patients/{team['pid']}", {"billing_hourly_cents": 4000})
    worked(api, db, team, 8, 60)
    inv = drafts(api)["created"][0]
    r = api.post(f"/invoices/{inv['id']}/issue")
    assert r.status_code == 422 and "pagador" in r.json["error"]
    assert date.fromisoformat(inv["due_date"])


def test_one_click_webhook_with_derived_token(api, app, db, team, billable, fake_asaas, monkeypatch):
    monkeypatch.delenv("ASAAS_WEBHOOK_TOKEN")
    assert api.get("/billing/status").json["webhook"] == "off"
    assert api.post("/billing/webhook").status_code == 200
    assert api.post("/billing/webhook").status_code == 200  # de novo: corrige, não duplica
    assert len(fake_asaas.webhooks) == 1
    wh = fake_asaas.webhooks["wh_1"]
    assert wh["url"].endswith("/webhooks/asaas") and "PAYMENT_RECEIVED" in wh["events"] and "TRANSFER_DONE" in wh["events"]
    token = wh["authToken"]
    assert len(token) == 64
    assert api.get("/billing/status").json["webhook"] == "on"
    inv = drafts(api)["created"][0]
    api.post(f"/invoices/{inv['id']}/issue")
    event = {"id": "evt_x", "event": "PAYMENT_RECEIVED", "payment": {"id": "pay_1", "status": "RECEIVED"}}
    c = app.test_client()
    assert c.post("/webhooks/asaas", json=event, headers={"asaas-access-token": "errado"}).status_code == 401
    assert c.post("/webhooks/asaas", json=event, headers={"asaas-access-token": token}).status_code == 200
    assert db.query("SELECT status FROM invoices WHERE id = %s", (inv["id"],))[0]["status"] == "paid"
