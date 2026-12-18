"""Repasse por Pix via Asaas (https://docs.asaas.com).

- Envio: POST /v3/transfers com value, operationType PIX, pixAddressKey e pixAddressKeyType; header access_token.
  A criação não significa pagamento feito: o status final chega pelo webhook (TRANSFER_DONE, TRANSFER_FAILED...).
- Webhook: /webhooks/asaas, autenticado pelo header asaas-access-token (token definido ao criar o webhook
  no Asaas, guardado em ASAAS_WEBHOOK_TOKEN). Eventos são idempotentes pelo id do evento.

Configuração: ASAAS_API_KEY e ASAAS_ENV (sandbox | production). Sem chave, o pagamento é manual:
o admin paga no banco e registra a referência no app.
"""
from __future__ import annotations

import hmac
import logging
import os
from typing import Any

import requests
from flask import Blueprint, abort, request
from psycopg.types.json import Jsonb

from heroku_app import get_db

log = logging.getLogger(__name__)
URLS = {"sandbox": "https://api-sandbox.asaas.com/v3", "production": "https://api.asaas.com/v3"}


def configured() -> bool:
    return bool(os.getenv("ASAAS_API_KEY"))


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


STATUS_MAP = {"DONE": "done", "FAILED": "failed", "CANCELLED": "failed", "PENDING": "processing",
              "BANK_PROCESSING": "processing", "BLOCKED": "processing"}

webhook = Blueprint("asaas", __name__)


@webhook.post("/webhooks/asaas")
def asaas_webhook():
    token = os.getenv("ASAAS_WEBHOOK_TOKEN", "")
    if not token:
        abort(503)
    if not hmac.compare_digest(request.headers.get("asaas-access-token", "").encode(), token.encode()):
        abort(401)
    payload = request.get_json(silent=True) or {}
    event, transfer = str(payload.get("event", "")), payload.get("transfer")
    event_id = str(payload.get("id") or f"{event}:{(transfer or {}).get('id')}")
    if not event.startswith("TRANSFER_") or not isinstance(transfer, dict):
        return {"ok": True}  # outros eventos (cobranças) ficam para depois
    from .payouts import apply_provider_status
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO asaas_events (id, event, payload) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (event_id[:200], event[:60], Jsonb(payload)))
        if cur.rowcount:
            apply_provider_status(cur, str(transfer.get("id", "")), str(transfer.get("status", "")),
                                  receipt_url=transfer.get("transactionReceiptUrl"),
                                  fail_reason=transfer.get("failReason"))
    return {"ok": True}
