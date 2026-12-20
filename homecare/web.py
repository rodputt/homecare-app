"""Páginas do front-end: entrada, convite, painel da equipe, app do cuidador e portal da família.

As páginas são cascas leves; os dados vêm da API (/api/v1) por JavaScript. Contas de demonstração
(DEMO_MODE=1) entram com um clique, só as de e-mail @homecare.test criadas pelo seed.py.
"""
from __future__ import annotations

import os
import re

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request

from heroku_app import get_db

from .auth import STAFF, load_user, start_session
from .http import ApiError, csrf_guard
from .lines import line_of_category
from .nativo import is_app

bp = Blueprint("web", __name__)
DEMO_DOMAIN = "@homecare.test"

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; img-src 'self' data: blob: https:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self' https://accounts.google.com")


def demo_mode() -> bool:
    return os.getenv("DEMO_MODE") == "1" or bool(current_app.config.get("DEMO_MODE"))


# As contas de teste aparecem no app só desta versão em diante: a 1.0.0 está na revisão da Apple.
DEMO_APP_SINCE = (1, 0, 1)
APP_VERSION = re.compile(r"\bEcaApp-(?:iOS|Android)/(\d+)\.(\d+)(?:\.(\d+))?")


def shows_demo() -> bool:
    """A lista de um toque na tela de entrada: com DEMO_MODE, no navegador e no app 1.0.1 ou mais novo."""
    if not demo_mode():
        return False
    if not is_app():
        return True
    m = APP_VERSION.search(request.headers.get("User-Agent", ""))
    return bool(m) and tuple(int(n or 0) for n in m.groups()) >= DEMO_APP_SINCE


@bp.after_app_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    if resp.mimetype == "text/html":
        resp.headers.setdefault("Content-Security-Policy", CSP)
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


def home_for(user: dict | None) -> str:
    if user is None:
        return "/entrar"
    if user["role"] in STAFF:
        return "/painel"
    return {"caregiver": "/app", "family": "/familia"}.get(user["role"], "/entrar?login=sem-acesso")


@bp.get("/")
def index():
    """Quem chega pelo navegador sem sessão vê a landing; quem já entrou e o app nativo vão direto para o app."""
    user = load_user()
    if user or is_app():
        return redirect(home_for(user))
    return render_template("landing.html")


@bp.get("/entrar")
def login_page():
    user = load_user()
    if user and not request.args.get("login"):
        return redirect(home_for(user))
    google = current_app.extensions["google_login"].configured()
    return render_template("entrar.html", google=google, demo=shows_demo(), error=request.args.get("login"),
                           excluida=request.args.get("excluida") == "1")


@bp.get("/convite/<token>")
def invite_page(token: str):
    return render_template("convite.html", token=token)


@bp.get("/painel")
def panel():
    user = load_user()
    if user is None or user["role"] not in STAFF:
        return redirect(home_for(user) if user else "/entrar")
    return render_template("painel.html", user=user, demo=demo_mode())


@bp.get("/app")
def caregiver_app():
    user = load_user()
    if user is None or user["role"] != "caregiver":
        return redirect(home_for(user) if user else "/entrar")
    return render_template("app.html", user=user, line=caregiver_line(user["id"]))


@bp.get("/familia")
def family_app():
    user = load_user()
    if user is None or user["role"] != "family":
        return redirect(home_for(user) if user else "/entrar")
    return render_template("familia.html", user=user, line=family_line(user["id"]))


def caregiver_line(user_id: int) -> str:
    """Diarista vê o app da limpeza (amarelo, "visita"); cuidadora e enfermagem, o do cuidado."""
    rows = get_db().query("SELECT category FROM caregivers WHERE user_id = %s", (user_id,))
    return line_of_category(rows[0]["category"] if rows else None)


def family_line(user_id: int) -> str:
    """Cliente que só contrata limpeza vê o portal da limpeza; quem tem cuidado (ou os dois) vê o do cuidado."""
    rows = get_db().query("SELECT DISTINCT p.service_line FROM patient_contacts pc JOIN patients p ON p.id = pc.patient_id "
                          "WHERE pc.user_id = %s AND p.status <> 'discharged'", (user_id,))
    lines = {r["service_line"] for r in rows}
    return "cleaning" if lines == {"cleaning"} else "care"


# --------------------------------------------------------------------------- demonstração

@bp.get("/entrar/demo")
def demo_accounts():
    if not demo_mode():
        abort(404)
    rows = get_db().query("SELECT id, role, name, email FROM users WHERE email LIKE %s AND status = 'active' "
                          "ORDER BY CASE role WHEN 'admin' THEN 0 WHEN 'coordinator' THEN 1 WHEN 'family' THEN 3 ELSE 2 END, name",
                          ("%" + DEMO_DOMAIN,))
    return jsonify(rows)


@bp.post("/entrar/demo/<int:uid>")
def demo_login(uid: int):
    if not demo_mode():
        abort(404)
    try:
        csrf_guard()
    except ApiError as exc:
        return exc.response()
    rows = get_db().query("SELECT id, agency_id, role, name, email, phone, status FROM users WHERE id = %s "
                          "AND email LIKE %s AND status = 'active'", (uid, "%" + DEMO_DOMAIN))
    if not rows:
        abort(404)
    start_session(rows[0])
    return jsonify({"next": home_for(rows[0])})
