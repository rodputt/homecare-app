"""Login por código (WhatsApp ou e-mail) e convites.

- O admin cadastra a pessoa e envia o convite: um link com token (válido 7 dias) por WhatsApp e e-mail.
  Ao aceitar o contrato e o termo de privacidade, a conta fica ativa e o consentimento é registrado.
  Pelo WhatsApp, o botão "Aceito" faz o mesmo (o próprio número prova a posse).
- Depois, a pessoa entra com um código de 6 dígitos enviado ao WhatsApp ou ao e-mail cadastrado.
  Código vale 10 minutos, 5 tentativas; no máximo 3 códigos a cada 15 minutos por destino.
  A resposta do pedido de código é sempre a mesma, exista a conta ou não.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin

from flask import Blueprint, current_app, jsonify, request

from heroku_app import get_db

from . import mail
from .audit import audit
from .auth import start_session
from .http import ApiError, Fields, body, csrf_guard, normalize_phone, to_json
from .messages import enqueue

TERMS_VERSION = "2026-12"
CODE_TTL = timedelta(minutes=10)
CODE_ATTEMPTS = 5
CODES_PER_WINDOW = 3
CODE_WINDOW = timedelta(minutes=15)
INVITE_TTL = timedelta(days=7)

bp = Blueprint("accounts", __name__, url_prefix="/auth")


@bp.before_request
def _guard():
    csrf_guard()


@bp.errorhandler(ApiError)
def _err(exc: ApiError):
    return exc.response()


def _hash(value: str) -> str:
    return hmac.new(str(current_app.secret_key).encode(), value.encode(), hashlib.sha256).hexdigest()


def parse_destination(raw: str) -> tuple[str, str] | None:
    raw = (raw or "").strip()
    if "@" in raw:
        email = raw.lower()
        return ("email", email) if len(email) <= 254 and "." in email.split("@")[-1] else None
    phone = normalize_phone(raw)
    return ("whatsapp", phone) if phone else None


def _client_ip() -> str:
    return (request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or "")[:64]


# --------------------------------------------------------------------------- códigos

def issue_code(cur: Any, user: dict, channel: str, destination: str, purpose: str = "login") -> str | None:
    """Gera e envia um código. None se o limite de envio foi atingido."""
    cur.execute("SELECT count(*) AS n FROM auth_codes WHERE destination = %s AND created_at > now() - %s",
                (destination, CODE_WINDOW))
    if cur.fetchone()["n"] >= CODES_PER_WINDOW:
        return None
    code = f"{secrets.randbelow(10 ** 6):06d}"
    cur.execute("UPDATE auth_codes SET consumed_at = now() WHERE destination = %s AND consumed_at IS NULL",
                (destination,))
    cur.execute("INSERT INTO auth_codes (user_id, channel, destination, purpose, code_hash, expires_at, ip) "
                "VALUES (%s, %s, %s, %s, %s, now() + %s, %s)",
                (user["id"], channel, destination, purpose, _hash(f"{destination}:{code}"), CODE_TTL, _client_ip()))
    if channel == "whatsapp":
        enqueue(cur, phone=destination, kind="login_code", params={"code": code}, agency_id=user["agency_id"],
                user_id=user["id"])
    else:
        mail.send(destination, f"Seu código de acesso: {code}",
                  f"Olá, {user['name']}.\n\nSeu código de acesso é {code}. Ele vale 10 minutos.\n"
                  "Se não foi você que pediu, ignore este e-mail.")
    return code


@bp.post("/code/request")
def request_code():
    f = Fields(body())
    f.text("destination", required=True, max_len=254)
    f.check()
    parsed = parse_destination(f.out["destination"])
    if parsed is None:
        raise ApiError(422, "informe um e-mail ou um celular com DDD")
    channel, destination = parsed
    if channel == "email" and not mail.available():
        raise ApiError(503, "login por e-mail indisponível no momento; use o WhatsApp")
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM auth_codes WHERE ip = %s AND created_at > now() - interval '1 hour'",
                    (_client_ip(),))
        if cur.fetchone()["n"] >= 20:
            raise ApiError(429, "muitas tentativas; espere um pouco")
        col = "email" if channel == "email" else "phone"
        cur.execute(f"SELECT * FROM users WHERE {col} = %s AND status = 'active'", (destination,))
        user = cur.fetchone()
        if user is not None:
            issue_code(cur, user, channel, destination)
    return jsonify({"ok": True, "channel": channel,
                    "message": "Se houver uma conta ativa com esse contato, enviamos um código de 6 dígitos."})


@bp.post("/code/verify")
def verify_code():
    f = Fields(body())
    f.text("destination", required=True, max_len=254)
    f.text("code", required=True, max_len=6)
    f.check()
    parsed = parse_destination(f.out["destination"])
    if parsed is None:
        raise ApiError(422, "contato inválido")
    channel, destination = parsed
    code = f.out["code"]
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM auth_codes WHERE destination = %s AND consumed_at IS NULL AND expires_at > now() "
                    "ORDER BY id DESC LIMIT 1 FOR UPDATE", (destination,))
        row = cur.fetchone()
        if row is None or row["attempts"] >= CODE_ATTEMPTS:
            raise ApiError(401, "código inválido ou expirado; peça outro")
        if not hmac.compare_digest(row["code_hash"], _hash(f"{destination}:{code}")):
            cur.execute("UPDATE auth_codes SET attempts = attempts + 1 WHERE id = %s", (row["id"],))
            conn.commit()
            raise ApiError(401, "código incorreto")
        cur.execute("UPDATE auth_codes SET consumed_at = now() WHERE id = %s", (row["id"],))
        verified = "email_verified_at" if channel == "email" else "phone_verified_at"
        cur.execute(f"UPDATE users SET {verified} = coalesce({verified}, now()) WHERE id = %s AND status = 'active' "
                    "RETURNING id, agency_id, role, name, email, phone, status", (row["user_id"],))
        user = cur.fetchone()
        if user is None:
            raise ApiError(403, "conta desativada")
        audit(cur, user["agency_id"], user["id"], f"login:{channel}", "users", user["id"])
    start_session(user)
    return jsonify({"ok": True, "user": user})


# --------------------------------------------------------------------------- convites

def invite_link(token: str) -> str:
    base = current_app.config.get("BASE_URL") or request.host_url
    return urljoin(base.rstrip("/") + "/", f"convite/{token}")


def create_invite(cur: Any, user: dict, actor: dict) -> dict:
    if user["status"] == "disabled":
        raise ApiError(409, "conta desativada: reative antes de convidar")
    if not user["phone"] and not user["email"]:
        raise ApiError(422, "cadastre um celular ou e-mail antes de convidar")
    token = secrets.token_urlsafe(24)
    cur.execute("UPDATE invites SET expires_at = least(expires_at, now()) WHERE user_id = %s AND accepted_at IS NULL",
                (user["id"],))
    cur.execute("INSERT INTO invites (agency_id, user_id, token_hash, expires_at, created_by) "
                "VALUES (%s, %s, %s, now() + %s, %s) RETURNING id, expires_at",
                (user["agency_id"], user["id"], _hash("invite:" + token), INVITE_TTL, actor["id"]))
    inv = cur.fetchone()
    cur.execute("SELECT name FROM agencies WHERE id = %s", (user["agency_id"],))
    agency = cur.fetchone()["name"]
    link = invite_link(token)
    sent = []
    if user["phone"]:
        enqueue(cur, phone=user["phone"], kind="invite", params={"name": user["name"].split()[0], "agency": agency,
                                                                  "link": link},
                agency_id=user["agency_id"], user_id=user["id"], dedupe_key=f"invite:{inv['id']}")
        sent.append("whatsapp")
    if user["email"] and mail.available():
        try:
            mail.send(user["email"], f"Convite da {agency}",
                      f"Olá, {user['name']}.\n\nA {agency} convidou você para usar o app de escala e cuidado.\n"
                      f"Leia o contrato e o termo de privacidade e aceite pelo link (vale 7 dias):\n{link}\n")
            sent.append("email")
        except Exception:  # noqa: BLE001 - o WhatsApp ainda leva o convite
            current_app.logger.exception("falha ao enviar convite por e-mail")
    audit(cur, user["agency_id"], actor["id"], "invite", "users", user["id"], after={"sent": sent})
    return {"invite_id": inv["id"], "expires_at": inv["expires_at"], "sent": sent, "link": link}


def _invite_by_token(cur: Any, token: str) -> dict:
    cur.execute("SELECT i.*, u.name, u.role, u.status AS user_status, a.name AS agency FROM invites i "
                "JOIN users u ON u.id = i.user_id JOIN agencies a ON a.id = i.agency_id "
                "WHERE i.token_hash = %s FOR UPDATE OF i", (_hash("invite:" + token),))
    inv = cur.fetchone()
    if inv is None or inv["accepted_at"] or inv["expires_at"] < datetime.now(timezone.utc):
        raise ApiError(404, "convite inválido, usado ou expirado; peça um novo à coordenação")
    if inv["user_status"] == "disabled":
        raise ApiError(403, "conta desativada")
    return inv


def activate(cur: Any, user_id: int, *, channel: str) -> dict:
    """Aceite do contrato e do termo de privacidade: ativa a conta e grava o consentimento."""
    cur.execute("UPDATE users SET status = 'active', updated_at = now() WHERE id = %s AND status <> 'disabled' "
                "RETURNING id, agency_id, role, name, email, phone, status", (user_id,))
    user = cur.fetchone()
    if user is None:
        raise ApiError(403, "conta desativada")
    cur.execute("SELECT 1 FROM consents WHERE user_id = %s AND purpose = 'contrato_e_privacidade' "
                "AND terms_version = %s AND revoked_at IS NULL", (user_id, TERMS_VERSION))
    if cur.fetchone() is None:
        cur.execute("INSERT INTO consents (user_id, purpose, terms_version) VALUES (%s, 'contrato_e_privacidade', %s)",
                    (user_id, TERMS_VERSION))
    cur.execute("UPDATE invites SET accepted_at = now() WHERE user_id = %s AND accepted_at IS NULL", (user_id,))
    audit(cur, user["agency_id"], user_id, f"accept_terms:{channel}", "users", user_id,
          after={"terms_version": TERMS_VERSION})
    return user


@bp.get("/invite/<token>")
def invite_info(token: str):
    with get_db().connection() as conn, conn.cursor() as cur:
        inv = _invite_by_token(cur, token)
    return jsonify(to_json({"name": inv["name"], "role": inv["role"], "agency": inv["agency"],
                            "terms_version": TERMS_VERSION, "expires_at": inv["expires_at"]}))


@bp.post("/invite/<token>/accept")
def invite_accept(token: str):
    f = Fields(body())
    if f.boolean("accept_terms") is not True:
        raise ApiError(422, "é preciso aceitar o contrato e o termo de privacidade")
    with get_db().connection() as conn, conn.cursor() as cur:
        inv = _invite_by_token(cur, token)
        user = activate(cur, inv["user_id"], channel="link")
    start_session(user)
    return jsonify({"ok": True, "user": user})
