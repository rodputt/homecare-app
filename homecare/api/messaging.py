"""Convites, mensagens de WhatsApp (fila e caixa de entrada) e o simulador para testar sem a Meta."""
from __future__ import annotations

import secrets
import time

from flask import jsonify, request

from heroku_app import get_db
from psycopg.types.json import Jsonb

from ..accounts import create_invite
from ..auth import STAFF, current, require_role
from ..http import ApiError, Fields, body, normalize_phone, query_int, to_json
from ..lines import guard_category, staff_line
from . import api

REDACT = {"login_code"}  # o código de acesso nunca aparece no painel


def _owner_only() -> None:
    """O registro do WhatsApp mistura as duas centrais: só quem vê as duas (o dono) abre."""
    if staff_line():
        raise ApiError(403, "o registro do WhatsApp fica com o dono da empresa")


@api.post("/users/<int:uid>/invite")
@require_role(*STAFF)
def invite_user(uid: int):
    """Envia (ou reenvia) o convite por WhatsApp e e-mail. Coordenador convida cuidadores; admin, qualquer um."""
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM users WHERE id = %s AND agency_id = %s FOR UPDATE", (uid, me_["agency_id"]))
        user = cur.fetchone()
        if user is None:
            raise ApiError(404, "pessoa não encontrada")
        if user["role"] in STAFF and me_["role"] != "admin":
            raise ApiError(403, "só o admin convida a equipe")
        if user["role"] == "caregiver":
            cur.execute("SELECT category FROM caregivers WHERE user_id = %s", (uid,))
            guard_category(cur.fetchone()["category"], "pessoa")
        elif user["role"] in STAFF and staff_line() and user["service_line"] not in (None, staff_line()):
            raise ApiError(404, "pessoa não encontrada")
        out = create_invite(cur, user, me_)
    from ..whatsapp import configured
    if configured():
        out.pop("link")  # com WhatsApp de verdade, o link vai só para a pessoa
    return jsonify(to_json(out)), 201


@api.get("/whatsapp/status")
@require_role(*STAFF)
def wa_status():
    from ..whatsapp import allowed_peers, cfg, configured
    peers = allowed_peers()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT status, count(*) AS n FROM wa_outbox WHERE created_at > now() - interval '7 days' "
                    "GROUP BY status")
        out = {r["status"]: r["n"] for r in cur.fetchall()}
        cur.execute("SELECT count(*) AS n FROM wa_inbox WHERE status = 'review'")
        review = cur.fetchone()["n"]
    return jsonify({"configured": configured(), "mode": cfg("WA_MODE", "pilot"),
                    "pilot_numbers": None if peers is None else len(peers), "outbox_7d": out, "inbox_review": review})


@api.get("/whatsapp/outbox")
@require_role("admin")
def wa_outbox():
    """Mensagens enviadas (ou simuladas). Filtros: phone, user_id, shift_id, limit (até 200)."""
    _owner_only()
    me_ = current()
    sql = ("SELECT o.id, o.phone, o.user_id, u.name AS user_name, o.kind, o.params, o.status, o.delivery, "
           "o.last_error, o.attempts, o.shift_id, o.created_at, o.sent_at FROM wa_outbox o "
           "LEFT JOIN users u ON u.id = o.user_id WHERE (o.agency_id = %s OR o.agency_id IS NULL)")
    params: list = [me_["agency_id"]]
    phone = request.args.get("phone")
    if phone:
        sql += " AND o.phone = %s"
        params.append(normalize_phone(phone) or phone)
    for name in ("user_id", "shift_id"):
        v = query_int(name)
        if v is not None:
            sql += f" AND o.{name} = %s"
            params.append(v)
    limit = min(query_int("limit") or 50, 200)
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute(sql + " ORDER BY o.id DESC LIMIT %s", params + [limit])
        rows = cur.fetchall()
    from ..whatsapp import configured
    live = configured()
    for r in rows:
        if live and r["kind"] == "invite":
            r["params"] = {**r["params"], "link": "(enviado só para a pessoa)"}
        r["preview"] = _preview(r)
        if r["kind"] in REDACT:
            r["params"] = {"code": "••••••"}
    return jsonify(to_json(rows))


def _preview(row: dict) -> str:
    from ..messages import render
    if row["kind"] in REDACT:
        return "Seu código de acesso é ••••••."
    try:
        return render(row["kind"], row["params"])["text"]
    except Exception:  # noqa: BLE001
        return ""


@api.get("/whatsapp/inbox")
@require_role("admin")
def wa_inbox():
    """Mensagens recebidas; ?status=review mostra as que o bot não conseguiu processar."""
    _owner_only()
    me_ = current()
    status = request.args.get("status")
    sql = ("SELECT i.id, i.phone, u.name AS user_name, i.message, i.status, i.attempts, i.received_at FROM wa_inbox i "
           "LEFT JOIN users u ON u.phone = i.phone WHERE (u.agency_id = %s OR u.id IS NULL)")
    params: list = [me_["agency_id"]]
    if status in ("pending", "done", "review"):
        sql += " AND i.status = %s"
        params.append(status)
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute(sql + " ORDER BY i.id DESC LIMIT 100", params)
        return jsonify(to_json(cur.fetchall()))


@api.post("/whatsapp/simulate")
@require_role("admin")
def wa_simulate():
    """Simulador (só sem WhatsApp configurado): finge que `phone` mandou uma mensagem ao bot, processa na
    hora e devolve as respostas. {"phone", "text"} ou {"phone", "button"} ou {"phone", "lat", "lng"} ou
    {"phone", "audio": true} (nota de voz; a transcrição precisa estar ligada)."""
    _owner_only()
    from ..bot import process_inbox
    from ..whatsapp import SimulatedTransport, configured, dispatch_outbox
    if configured():
        raise ApiError(409, "o simulador só funciona sem WhatsApp configurado (WA_TOKEN vazio)")
    f = Fields(body())
    phone = f.phone("phone", required=True)
    text = f.text("text", max_len=2000)
    button = f.text("button", max_len=200)
    lat = f.number("lat", lo=-90, hi=90)
    lng = f.number("lng", lo=-180, hi=180)
    audio = bool(body().get("audio"))
    f.check()
    if audio:  # nota de voz simulada: o texto vem de TRANSCRIBE_DRY_TEXT (ou do campo text, nos testes)
        msg = {"kind": "audio", "text": "", "button": None, "media_id": "1", "mime": "audio/ogg"}
    elif button:
        msg = {"kind": "interactive", "text": "", "button": button, "media_id": None}
    elif lat is not None and lng is not None:
        msg = {"kind": "location", "text": "", "button": None, "media_id": None, "lat": lat, "lng": lng}
    elif text:
        msg = {"kind": "text", "text": text, "button": None, "media_id": None}
    else:
        raise ApiError(422, "envie text, button ou lat/lng")
    msg["at"] = int(time.time())
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT agency_id FROM users WHERE phone = %s", (phone,))
        owner = cur.fetchone()
        cur.execute("SELECT p.agency_id FROM patient_contacts c JOIN patients p ON p.id = c.patient_id "
                    "WHERE c.phone = %s LIMIT 1", (phone,))
        contact = cur.fetchone()
        if (owner and owner["agency_id"] != me_["agency_id"]) or (not owner and contact
                                                                    and contact["agency_id"] != me_["agency_id"]):
            raise ApiError(403, "número de outra empresa")
        cur.execute("SELECT coalesce(max(id), 0) AS last FROM wa_outbox WHERE phone = %s", (phone,))
        last = cur.fetchone()["last"]
        cur.execute("INSERT INTO wa_inbox (meta_id, phone, message) VALUES (%s, %s, %s)",
                    ("sim-" + secrets.token_hex(8), phone, Jsonb(msg)))
        cur.execute("UPDATE users SET wa_last_inbound_at = now() WHERE phone = %s", (phone,))
    tr = SimulatedTransport()
    process_inbox(tr)
    dispatch_outbox(tr)
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, kind, params, status FROM wa_outbox WHERE phone = %s AND id > %s ORDER BY id",
                    (phone, last))
        replies = cur.fetchall()
    for r in replies:
        r["preview"] = _preview(r)
        if r["kind"] in REDACT:
            r["params"] = {"code": "••••••"}
    return jsonify(to_json({"replies": replies}))
