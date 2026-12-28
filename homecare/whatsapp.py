"""Fronteira com a WhatsApp Cloud API da Meta.

Padrões do skill whatsapp-bot (flask_skills): webhook com assinatura HMAC verificada no corpo bruto,
número de telefone conferido, modo piloto com lista de telefones permitidos, chamadas HTTP com timeout
e sem redirect. O webhook só grava; quem processa e responde é o worker.

Sem WA_TOKEN configurado, o transporte é simulado: as mensagens ficam na fila com status `simulated`,
o que permite testar e demonstrar o app sem número de WhatsApp.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any

import requests
from flask import Blueprint, abort, current_app, request
from psycopg.types.json import Jsonb

from heroku_app import get_db

from .messages import KINDS, render, in_window

log = logging.getLogger(__name__)
PEER = re.compile(r"^[1-9][0-9]{7,14}$")
TEMPLATE_LANG = "pt_BR"


def cfg(name: str, default: str = "") -> str:
    try:
        value = current_app.config.get(name)
    except RuntimeError:
        value = None
    return str(value if value is not None else os.getenv(name, default)).strip()


def configured() -> bool:
    from .play_review import active
    if active():
        return False
    return bool(cfg("WA_TOKEN") and cfg("WA_PHONE_ID"))


def br_mobile(peer: str) -> str:
    """O WhatsApp manda celulares brasileiros antigos sem o 9 (55 + DDD + 8 dígitos). Cadastramos com o 9,
    então devolvemos o número com o 9 para achar a pessoa e conferir a lista do piloto."""
    if len(peer) == 12 and peer.startswith("55") and peer[4] in "6789":
        return peer[:4] + "9" + peer[4:]
    return peer


def allowed_peers() -> set[str] | None:
    """None = modo público. No modo piloto, só esses números recebem e são atendidos."""
    if cfg("WA_MODE", "pilot") == "public":
        return None
    return {p.strip().lstrip("+") for p in cfg("WA_ALLOWED_PEERS").split(",") if p.strip()}


def normalize(m: dict) -> dict | None:
    """Mensagem da Meta -> {kind, text, button, media_id, lat, lng}."""
    kind = m.get("type")
    out: dict[str, Any] = {"kind": kind, "text": "", "button": None, "media_id": None}
    if kind == "text":
        out["text"] = m.get("text", {}).get("body", "")[:2000]
    elif kind == "interactive":
        it = m.get("interactive", {})
        reply = it.get("button_reply") or it.get("list_reply") or {}
        out["button"] = str(reply.get("id", ""))[:200]
        out["text"] = str(reply.get("title", ""))[:200]
    elif kind == "button":  # resposta rápida de template
        out["button"] = str(m.get("button", {}).get("payload", ""))[:200]
        out["text"] = str(m.get("button", {}).get("text", ""))[:200]
    elif kind == "image":
        out["media_id"] = m.get("image", {}).get("id")
        out["text"] = m.get("image", {}).get("caption", "")[:2000]
    elif kind == "location":
        loc = m.get("location", {})
        try:
            out["lat"], out["lng"] = float(loc["latitude"]), float(loc["longitude"])
        except (KeyError, TypeError, ValueError):
            return None
    elif kind in ("audio", "video", "document", "sticker"):
        out["media_id"] = m.get(kind, {}).get("id")
        out["mime"] = str(m.get(kind, {}).get("mime_type", ""))[:100]
    else:
        return None
    return out


# --------------------------------------------------------------------------- webhook

webhook = Blueprint("whatsapp", __name__)


@webhook.get("/webhooks/whatsapp")
def challenge():
    verify = cfg("WA_VERIFY_TOKEN")
    if not verify or request.args.get("hub.mode") != "subscribe" or not hmac.compare_digest(
            request.args.get("hub.verify_token", "").encode(), verify.encode()):
        abort(403)
    return request.args.get("hub.challenge", ""), 200, {"Content-Type": "text/plain", "Cache-Control": "no-store"}


@webhook.post("/webhooks/whatsapp")
def inbound():
    secret = cfg("WA_SECRET")
    if not secret:
        abort(503)
    expected = "sha256=" + hmac.new(secret.encode(), request.get_data(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), request.headers.get("X-Hub-Signature-256", "").encode()):
        abort(403)
    payload = request.get_json(silent=True) or {}
    if payload.get("object") != "whatsapp_business_account":
        return "", 200
    store_webhook(payload)
    return "", 200


def store_webhook(payload: dict) -> int:
    phone_id, peers = cfg("WA_PHONE_ID"), allowed_peers()
    stored = 0
    with get_db().connection() as conn, conn.cursor() as cur:
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                v = change.get("value", {})
                if change.get("field") != "messages" or v.get("metadata", {}).get("phone_number_id") != phone_id:
                    continue
                for st in v.get("statuses", []):
                    errs = st.get("errors") or []
                    err = None
                    if errs and isinstance(errs[0], dict):  # motivo da falha de entrega (código e texto da Meta)
                        e = errs[0]
                        detail = (e.get("error_data") or {}).get("details") or e.get("message") or e.get("title") or ""
                        err = f"Meta {e.get('code', '')}: {detail}"[:300]
                    cur.execute("UPDATE wa_outbox SET delivery = %s, last_error = coalesce(%s, last_error) "
                                "WHERE meta_id = %s",
                                (str(st.get("status", ""))[:20], err, str(st.get("id", ""))))
                for m in v.get("messages", []):
                    peer = br_mobile(str(m.get("from", "")))
                    if not PEER.match(peer) or not m.get("id") or (peers is not None and peer not in peers):
                        continue
                    msg = normalize(m)
                    if msg is None:
                        continue
                    try:
                        msg["at"] = int(m["timestamp"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    cur.execute("INSERT INTO wa_inbox (meta_id, phone, message) VALUES (%s, %s, %s) "
                                "ON CONFLICT (meta_id) DO NOTHING", (m["id"], "+" + peer, Jsonb(msg)))
                    stored += cur.rowcount
                    cur.execute("UPDATE users SET wa_last_inbound_at = %s WHERE phone = %s",
                                (datetime.fromtimestamp(msg["at"], timezone.utc), "+" + peer))
        if stored:
            wake_worker(cur)
    return stored


WAKE_CHANNEL = "wa_wake"


def wake_worker(cur: Any) -> None:
    """Acorda o worker na hora (LISTEN/NOTIFY; o aviso só sai quando a transação confirma).
    Sem isso, código de login e respostas esperam o próximo ciclo de 30 s."""
    cur.execute("SELECT pg_notify(%s, '')", (WAKE_CHANNEL,))


# --------------------------------------------------------------------------- envio

def _api(method: str, url: str, **kw: Any) -> dict:
    from .play_review import active
    if active():
        raise RuntimeError("WhatsApp externo desativado na revisão")
    r = requests.request(method, url, timeout=(4, 20), allow_redirects=False, **kw)
    if not 200 <= r.status_code < 300:
        detail = ""
        try:
            detail = str(r.json().get("error", {}).get("message", ""))[:200]
        except ValueError:
            pass
        raise RuntimeError(f"Graph HTTP {r.status_code} {detail}".strip())
    return r.json()


class MetaTransport:
    def __init__(self) -> None:
        version = cfg("WA_GRAPH_VERSION", "v23.0")
        if not re.fullmatch(r"v[0-9]+\.[0-9]+", version):
            raise ValueError("WA_GRAPH_VERSION inválido")
        self.base = f"https://graph.facebook.com/{version}/{cfg('WA_PHONE_ID')}"
        self.headers = {"Authorization": "Bearer " + cfg("WA_TOKEN")}
        self.simulated = False

    def _post(self, body: dict) -> str:
        body = {"messaging_product": "whatsapp", **body}
        return _api("POST", self.base + "/messages", headers=self.headers, json=body)["messages"][0]["id"]

    def send_free(self, to: str, rendered: dict) -> str:
        text, buttons, rows = rendered["text"], rendered.get("buttons"), rendered.get("rows")
        if buttons:
            action = {"buttons": [{"type": "reply", "reply": {"id": k, "title": t[:20]}} for k, t in buttons[:3]]}
            return self._post({"to": to, "type": "interactive", "interactive": {
                "type": "button", "body": {"text": text[:1024]}, "action": action}})
        if rows:
            action = {"button": "Ver opções", "sections": [{"rows": [{"id": k, "title": t[:24]} for k, t in rows[:10]]}]}
            return self._post({"to": to, "type": "interactive", "interactive": {
                "type": "list", "body": {"text": text[:1024]}, "action": action}})
        return self._post({"to": to, "type": "text", "text": {"body": text[:4096]}})

    def download_media(self, media_id: str, max_bytes: int = 5 * 1024 * 1024) -> bytes:
        """Baixa uma mídia recebida (foto de nota). Primeiro pega a URL, depois o arquivo, com limite."""
        if not re.fullmatch(r"[0-9]{1,30}", str(media_id)):
            raise ValueError("media_id inválido")
        version = self.base.split("/")[3]
        info = _api("GET", f"https://graph.facebook.com/{version}/{media_id}", headers=self.headers)
        if int(info.get("file_size") or 0) > max_bytes:
            raise ValueError("arquivo grande demais")
        url = str(info.get("url", ""))
        if not url.startswith("https://"):
            raise ValueError("URL de mídia inesperada")
        with requests.get(url, headers=self.headers, timeout=(4, 30), allow_redirects=False, stream=True) as r:
            r.raise_for_status()
            data = r.raw.read(max_bytes + 1, decode_content=True)
        if len(data) > max_bytes:
            raise ValueError("arquivo grande demais")
        return data

    def typing(self, message_id: str) -> None:
        """Marca a mensagem como lida e mostra "digitando..." (some ao responder ou em 25 s). Melhor esforço."""
        try:
            _api("POST", self.base + "/messages", headers=self.headers, json={
                "messaging_product": "whatsapp", "status": "read", "message_id": message_id,
                "typing_indicator": {"type": "text"}})
        except Exception as exc:  # noqa: BLE001 - sem indicador a conversa segue igual
            log.info("indicador de digitando falhou: %s", exc)

    def send_template(self, to: str, name: str, params: list[str], buttons: list[str]) -> str:
        components: list[dict] = []
        if params:
            components.append({"type": "body", "parameters": [{"type": "text", "text": str(p)[:1000]} for p in params]})
        for i, payload in enumerate(buttons):
            components.append({"type": "button", "sub_type": "quick_reply", "index": str(i),
                               "parameters": [{"type": "payload", "payload": payload}]})
        if name == "codigo_acesso":  # template de autenticação: botão de copiar código
            components.append({"type": "button", "sub_type": "url", "index": "0",
                               "parameters": [{"type": "text", "text": str(params[0])}]})
        return self._post({"to": to, "type": "template", "template": {
            "name": name, "language": {"code": TEMPLATE_LANG}, "components": components}})


class SimulatedTransport:
    """Sem conta da Meta: registra o que seria enviado."""
    simulated = True

    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []

    def send_free(self, to: str, rendered: dict) -> str:
        self.sent.append((to, rendered))
        log.info("whatsapp simulado para %s: %s", to[:6] + "…", rendered["text"][:80])
        return f"sim-{len(self.sent)}"

    def send_template(self, to: str, name: str, params: list[str], buttons: list[str]) -> str:
        self.sent.append((to, {"template": name, "params": params, "buttons": buttons}))
        return f"sim-{len(self.sent)}"

    def download_media(self, media_id: str, max_bytes: int = 5 * 1024 * 1024) -> bytes:
        raise RuntimeError("modo simulado: sem download de mídia")

    def typing(self, message_id: str) -> None:
        return None


def transport() -> MetaTransport | SimulatedTransport:
    return MetaTransport() if configured() else SimulatedTransport()


def dispatch_outbox(tr: Any = None, limit: int = 50) -> dict:
    """Envia o que está na fila. Cada mensagem: travada, enviada fora da transação do banco, registrada.
    Dentro da janela de 24h vai como texto com botões; fora, como template; sem template, é pulada."""
    tr = tr or transport()
    stats = {"sent": 0, "simulated": 0, "skipped": 0, "failed": 0}
    db = get_db()
    peers = allowed_peers()
    for _ in range(limit):
        with db.connection() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT o.*, u.wa_last_inbound_at FROM wa_outbox o LEFT JOIN users u ON u.id = o.user_id "
                "WHERE o.status = 'pending' AND o.not_before <= now() AND o.attempts < 5 "
                "ORDER BY o.not_before, o.id LIMIT 1 FOR UPDATE OF o SKIP LOCKED")
            row = cur.fetchone()
            if row is None:
                break
            cur.execute("UPDATE wa_outbox SET attempts = attempts + 1 WHERE id = %s", (row["id"],))
        kind = KINDS[row["kind"]]
        params = row["params"]
        to = row["phone"].lstrip("+")
        status, meta_id, error = "failed", None, None
        try:
            if peers is not None and not tr.simulated and to not in peers:
                status, error = "skipped", "fora da lista do piloto (WA_ALLOWED_PEERS)"
            elif row["kind"] in ("text",) or in_window(row["wa_last_inbound_at"], datetime.now(timezone.utc)):
                meta_id = tr.send_free(to, render(row["kind"], params))
                status = "simulated" if tr.simulated else "sent"
            elif kind.template:
                meta_id = tr.send_template(to, kind.template, [params[k] for k in kind.template_params],
                                           kind.template_buttons(params) if kind.template_buttons else [])
                status = "simulated" if tr.simulated else "sent"
            else:
                status, error = "skipped", "fora da janela de 24h e sem template"
        except Exception as exc:  # noqa: BLE001 - registra e tenta de novo depois (até 5 vezes)
            error = str(exc)[:300]
            status = "pending"
            log.warning("falha ao enviar wa_outbox %s: %s", row["id"], error)
        with db.connection() as conn, conn.cursor() as cur:
            final = status if status != "pending" or row["attempts"] + 1 < 5 else "failed"
            cur.execute("UPDATE wa_outbox SET status = %s, meta_id = %s, last_error = %s, "
                        "sent_at = CASE WHEN %s IN ('sent', 'simulated') THEN now() END, "
                        "not_before = CASE WHEN %s = 'pending' THEN now() + interval '2 minutes' ELSE not_before END "
                        "WHERE id = %s", (final, meta_id, error, final, final, row["id"]))
        stats[final if final in stats else "failed"] += 1 if final != "pending" else 0
    return stats
