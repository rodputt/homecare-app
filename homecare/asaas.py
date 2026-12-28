"""Asaas (https://docs.asaas.com): cobrança das famílias e repasse por Pix aos cuidadores.

Cobrança (entrada):
- Cliente: POST /v3/customers (name, cpfCnpj, email, mobilePhone, externalReference "contact:<id>").
- Cobrança: POST /v3/payments com billingType UNDEFINED (a família escolhe Pix, boleto ou cartão na fatura
  do Asaas, invoiceUrl), value, dueDate e externalReference "invoice:<id>". Pix copia e cola: GET /payments/<id>/pixQrCode.
- Status pelo webhook (PAYMENT_RECEIVED, PAYMENT_CONFIRMED, PAYMENT_OVERDUE, PAYMENT_REFUNDED, PAYMENT_DELETED...).
- Sandbox: POST /v3/sandbox/payment/<id>/confirm simula o pagamento.

Repasse (saída):

- Envio: POST /v3/transfers com value, operationType PIX, pixAddressKey e pixAddressKeyType; header access_token.
  A criação não significa pagamento feito: o status final chega pelo webhook (TRANSFER_DONE, TRANSFER_FAILED...).
- Webhook: /webhooks/asaas, autenticado pelo header asaas-access-token (token definido ao criar o webhook
  no Asaas: ASAAS_WEBHOOK_TOKEN, ou derivado do SECRET_KEY). O painel cadastra o webhook pela API
  (POST /v3/webhooks) com um clique. Eventos são idempotentes pelo id do evento.

Configuração: ASAAS_API_KEY e ASAAS_ENV (sandbox | production; sandbox se faltar). Sem chave, o pagamento é manual:
o admin paga no banco e registra a referência no app.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
from typing import Any

import requests
from flask import Blueprint, abort, current_app, request
from psycopg.types.json import Jsonb

from heroku_app import get_db

log = logging.getLogger(__name__)
URLS = {"sandbox": "https://api-sandbox.asaas.com/v3", "production": "https://api.asaas.com/v3"}


def configured() -> bool:
    from .play_review import active
    return not active() and bool(os.getenv("ASAAS_API_KEY"))


def base_url() -> str:
    env = os.getenv("ASAAS_ENV", "sandbox")
    if env not in URLS:
        raise RuntimeError("ASAAS_ENV deve ser sandbox ou production")
    return URLS[env]


class AsaasError(RuntimeError):
    def __init__(self, message: str, *, uncertain: bool = False):
        super().__init__(message)
        self.uncertain = uncertain  # True: não sabemos se a transferência foi criada


def create_pix_transfer(*, value_cents: int, pix_key: str, pix_key_type: str, description: str,
                        external_reference: str, session: Any = None) -> dict:
    from .play_review import active
    if active():
        raise AsaasError("Pix externo desativado na revisão")
    body = {"value": round(value_cents / 100, 2), "operationType": "PIX", "pixAddressKey": pix_key,
            "pixAddressKeyType": pix_key_type, "description": description[:140],
            "externalReference": external_reference}
    session = session or requests
    try:
        r = session.post(base_url() + "/transfers", json=body, timeout=(5, 30), allow_redirects=False,
                         headers={"access_token": os.environ["ASAAS_API_KEY"], "User-Agent": "homecare-app"})
    except requests.RequestException as exc:
        # Timeout depois de enviar: a transferência pode ter sido criada. Conferir no painel do Asaas.
        raise AsaasError(f"sem resposta do Asaas: {type(exc).__name__}", uncertain=True) from None
    if r.status_code >= 500:
        raise AsaasError(f"Asaas HTTP {r.status_code}", uncertain=True)
    data = r.json() if r.content else {}
    if r.status_code >= 400:
        errors = "; ".join(str(e.get("description", "")) for e in data.get("errors", []))[:300]
        raise AsaasError(errors or f"Asaas HTTP {r.status_code}")
    return data


def _call(method: str, path: str, *, json: dict | None = None, params: dict | None = None) -> dict:
    """Chamada genérica à API. Erro 4xx vira AsaasError com a mensagem do Asaas; rede/5xx é incerto."""
    from .play_review import active
    if active():
        raise AsaasError("Asaas externo desativado na revisão")
    try:
        r = requests.request(method, base_url() + path, json=json, params=params, timeout=(5, 30),
                             allow_redirects=False,
                             headers={"access_token": os.environ["ASAAS_API_KEY"], "User-Agent": "homecare-app"})
    except requests.RequestException as exc:
        raise AsaasError(f"sem resposta do Asaas: {type(exc).__name__}", uncertain=True) from None
    if r.status_code >= 500:
        raise AsaasError(f"Asaas HTTP {r.status_code}", uncertain=True)
    data = r.json() if r.content else {}
    if r.status_code >= 400:
        errors = "; ".join(str(e.get("description", "")) for e in data.get("errors", []))[:300]
        raise AsaasError(errors or f"Asaas HTTP {r.status_code}")
    return data


def env() -> str:
    return os.getenv("ASAAS_ENV", "sandbox")


def balance_cents() -> int | None:
    try:
        return round(float(_call("GET", "/finance/balance").get("balance", 0)) * 100)
    except (AsaasError, ValueError, TypeError):
        return None


def ensure_customer(*, name: str, cpf_cnpj: str, email: str | None, phone: str | None, reference: str) -> str:
    """Id do cliente no Asaas: procura pelo externalReference antes de criar (sem duplicar)."""
    found = _call("GET", "/customers", params={"externalReference": reference, "limit": 1}).get("data") or []
    if found:
        return str(found[0]["id"])
    body = {"name": name, "cpfCnpj": cpf_cnpj, "externalReference": reference, "notificationDisabled": True}
    if email:
        body["email"] = email
    if phone and phone.startswith("+55"):
        body["mobilePhone"] = phone[3:]
    return str(_call("POST", "/customers", json=body)["id"])


def create_payment(*, customer: str, value_cents: int, due_date: str, description: str, reference: str) -> dict:
    """Cria a cobrança, ou devolve a que já existe com o mesmo externalReference (repetir não duplica)."""
    found = _call("GET", "/payments", params={"externalReference": reference, "limit": 1}).get("data") or []
    live = [p for p in found if not p.get("deleted")]
    if live:
        return live[0]
    return _call("POST", "/payments", json={
        "customer": customer, "billingType": "UNDEFINED", "value": round(value_cents / 100, 2),
        "dueDate": due_date, "description": description[:500], "externalReference": reference})


def pix_copy_paste(payment_id: str) -> str | None:
    try:
        return _call("GET", f"/payments/{payment_id}/pixQrCode").get("payload")
    except AsaasError:
        return None  # Pix pode não estar habilitado na conta; a fatura do Asaas continua valendo


def delete_payment(payment_id: str) -> None:
    _call("DELETE", f"/payments/{payment_id}")


def sandbox_confirm(payment_id: str) -> dict:
    if env() != "sandbox":
        raise AsaasError("simulação de pagamento só existe no sandbox")
    return _call("POST", f"/sandbox/payment/{payment_id}/confirm")


WEBHOOK_EVENTS = [
    "PAYMENT_CONFIRMED", "PAYMENT_RECEIVED", "PAYMENT_OVERDUE", "PAYMENT_REFUNDED", "PAYMENT_DELETED",
    "PAYMENT_RESTORED", "PAYMENT_RECEIVED_IN_CASH_UNDONE",
    "TRANSFER_PENDING", "TRANSFER_IN_BANK_PROCESSING", "TRANSFER_BLOCKED", "TRANSFER_DONE", "TRANSFER_FAILED",
    "TRANSFER_CANCELLED",
]


def webhook_token() -> str:
    """Senha do webhook: ASAAS_WEBHOOK_TOKEN se existir; senão derivada do SECRET_KEY do app (64 caracteres),
    para o admin ligar a baixa automática com um clique, sem criar outra variável."""
    explicit = os.getenv("ASAAS_WEBHOOK_TOKEN", "")
    if explicit:
        return explicit
    secret = str(current_app.secret_key or "")
    return hmac.new(secret.encode(), b"asaas-webhook-v1", hashlib.sha256).hexdigest() if secret else ""


def webhook_state(url: str) -> dict | None:
    """O webhook do Asaas que aponta para a nossa URL (ativo, pausado por falhas...), ou None."""
    for w in _call("GET", "/webhooks", params={"limit": 100}).get("data") or []:
        if str(w.get("url", "")).rstrip("/") == url.rstrip("/"):
            return w
    return None


def ensure_webhook(url: str, email: str) -> dict:
    """Cadastra (ou corrige) o webhook no Asaas com a nossa URL, a nossa senha e os eventos de cobrança e Pix."""
    body = {"name": "Eça Home Care", "url": url, "email": email, "enabled": True, "interrupted": False,
            "apiVersion": 3, "authToken": webhook_token(), "sendType": "SEQUENTIALLY", "events": WEBHOOK_EVENTS}
    found = webhook_state(url)
    if found:
        return _call("PUT", f"/webhooks/{found['id']}", json=body)
    return _call("POST", "/webhooks", json=body)


STATUS_MAP = {"DONE": "done", "FAILED": "failed", "CANCELLED": "failed", "PENDING": "processing",
              "BANK_PROCESSING": "processing", "BLOCKED": "processing"}

webhook = Blueprint("asaas", __name__)


@webhook.post("/webhooks/asaas")
def asaas_webhook():
    token = webhook_token()
    if not token:
        abort(503)
    if not hmac.compare_digest(request.headers.get("asaas-access-token", "").encode(), token.encode()):
        abort(401)
    payload = request.get_json(silent=True) or {}
    event, transfer = str(payload.get("event", "")), payload.get("transfer")
    event_id = str(payload.get("id") or f"{event}:{(transfer or {}).get('id')}")
    payment = payload.get("payment")
    if event.startswith("PAYMENT_") and isinstance(payment, dict):
        event_id = str(payload.get("id") or f"{event}:{payment.get('id')}:{payment.get('status')}")
        from .billing import apply_payment_event
        with get_db().connection() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO asaas_events (id, event, payload) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                        (event_id[:200], event[:60], Jsonb(payload)))
            if cur.rowcount:
                apply_payment_event(cur, event, payment)
        return {"ok": True}
    if not event.startswith("TRANSFER_") or not isinstance(transfer, dict):
        return {"ok": True}
    from .payouts import apply_provider_status
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO asaas_events (id, event, payload) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (event_id[:200], event[:60], Jsonb(payload)))
        if cur.rowcount:
            apply_provider_status(cur, str(transfer.get("id", "")), str(transfer.get("status", "")),
                                  receipt_url=transfer.get("transactionReceiptUrl"),
                                  fail_reason=transfer.get("failReason"))
    return {"ok": True}
