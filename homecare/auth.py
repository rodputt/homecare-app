"""Contas e permissões.

Login Google (skill google-login) para admin e coordenador. A conta precisa existir antes: o admin
cadastra a pessoa pelo e-mail e o primeiro login Google liga a conta ao `sub` do Google. A exceção é o
primeiro admin, criado a partir de ADMIN_EMAILS. Login por código de WhatsApp e e-mail entra na fase 2.
"""
from __future__ import annotations

import functools
import os
from typing import Any

from flask import g, redirect, session

from heroku_app import get_db

from .audit import audit
from .http import ApiError

ROLES = ("admin", "coordinator", "caregiver", "family")
STAFF = ("admin", "coordinator")


def _admin_emails() -> set[str]:
    return {e.strip().lower() for e in os.getenv("ADMIN_EMAILS", "").split(",") if e.strip()}


def load_user() -> dict | None:
    """O usuário da sessão, relido do banco a cada requisição (conta desativada perde o acesso na hora)."""
    if "user" in g:
        return g.user
    uid = session.get("uid")
    user = None
    if uid:
        rows = get_db().query(
            "SELECT id, agency_id, role, name, email, phone, status, service_line FROM users WHERE id = %s", (uid,))
        if rows and rows[0]["status"] == "active":
            user = rows[0]
        else:
            session.clear()
    g.user = user
    return user


def require_role(*roles: str):
    def deco(view):
        @functools.wraps(view)
        def wrapper(*args, **kwargs):
            user = load_user()
            if user is None:
                raise ApiError(401, "faça login")
            if roles and user["role"] not in roles:
                raise ApiError(403, "sem permissão para esta ação")
            return view(*args, **kwargs)
        return wrapper
    return deco


def current() -> dict:
    user = load_user()
    if user is None:  # pragma: no cover - require_role já barra
        raise ApiError(401, "faça login")
    return user


def start_session(user: dict) -> None:
    from . import play_review
    reviewing = play_review.active()
    session.clear()
    session.permanent = True
    session["uid"] = user["id"]
    if reviewing:
        session[play_review.FLAG] = True


def on_google_login(profile: dict) -> Any:
    """Gancho do google-login: liga o perfil Google a uma conta existente ou cria o primeiro admin."""
    sub, email, name = profile["sub"], profile["email"], profile.get("name") or profile["email"]
    db = get_db()
    with db.connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM users WHERE google_sub = %s", (sub,))
        user = cur.fetchone()
        if user is None:
            cur.execute("SELECT * FROM users WHERE email = %s FOR UPDATE", (email,))
            user = cur.fetchone()
            if user is not None:
                if user["google_sub"] and user["google_sub"] != sub:
                    return redirect("/?login=conflito")
                if user["status"] == "disabled":
                    return redirect("/?login=desativada")
                cur.execute(
                    "UPDATE users SET google_sub = %s, status = 'active', email_verified_at = now(), "
                    "updated_at = now() WHERE id = %s RETURNING *", (sub, user["id"]))
                user = cur.fetchone()
                audit(cur, user["agency_id"], user["id"], "link_google", "users", user["id"])
            elif email in _admin_emails():
                cur.execute("SELECT id FROM agencies ORDER BY id LIMIT 1")
                agency = cur.fetchone()
                if agency is None:
                    cur.execute("INSERT INTO agencies (name) VALUES (%s) RETURNING id",
                                (os.getenv("AGENCY_NAME", "Home Care"),))
                    agency = cur.fetchone()
                cur.execute(
                    "INSERT INTO users (agency_id, role, name, email, google_sub, status, email_verified_at) "
                    "VALUES (%s, 'admin', %s, %s, %s, 'active', now()) RETURNING *",
                    (agency["id"], name, email, sub))
                user = cur.fetchone()
                audit(cur, user["agency_id"], user["id"], "bootstrap_admin", "users", user["id"])
            else:
                return redirect("/?login=sem-conta")
        if user["status"] == "disabled":
            return redirect("/?login=desativada")
    start_session(user)
    return None
