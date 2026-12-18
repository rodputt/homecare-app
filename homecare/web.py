"""Páginas do front-end: entrada, convite, painel da equipe, app do cuidador e portal da família.

As páginas são cascas leves; os dados vêm da API (/api/v1) por JavaScript. Contas de demonstração
(DEMO_MODE=1) entram com um clique, só as de e-mail @homecare.test criadas pelo seed.py.
"""
from __future__ import annotations

import os

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request

from heroku_app import get_db

from .auth import STAFF, load_user, start_session
from .http import ApiError, csrf_guard

bp = Blueprint("web", __name__)
DEMO_DOMAIN = "@homecare.test"

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; img-src 'self' data: https:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self' https://accounts.google.com")


def demo_mode() -> bool:
    return os.getenv("DEMO_MODE") == "1" or bool(current_app.config.get("DEMO_MODE"))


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
    return redirect(home_for(load_user()))


@bp.get("/entrar")
def login_page():
    user = load_user()
    if user and not request.args.get("login"):
        return redirect(home_for(user))
    google = current_app.extensions["google_login"].configured()
    return render_template("entrar.html", google=google, demo=demo_mode(), error=request.args.get("login"),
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
    return render_template("app.html", user=user)


@bp.get("/familia")
def family_app():
    user = load_user()
    if user is None or user["role"] != "family":
        return redirect(home_for(user) if user else "/entrar")
    return render_template("familia.html", user=user)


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
