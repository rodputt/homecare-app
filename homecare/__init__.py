"""Home Care: central de operação de cuidadores e idosos (Flask + PostgreSQL no Heroku)."""
from __future__ import annotations

import os
from datetime import timedelta

from flask import Flask, redirect, request

from google_login import GoogleLogin
from heroku_app import HerokuApp
from s3_uploads import S3Uploads

from .auth import on_google_login
from .http import ApiError

heroku = HerokuApp()


def create_app(config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY"),
        BASE_URL=os.environ.get("BASE_URL", ""),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
        JSON_SORT_KEYS=False,
        MAX_CONTENT_LENGTH=1_000_000,
    )
    app.json.ensure_ascii = False
    if config:
        app.config.update(config)
    if not app.config["SECRET_KEY"]:
        if os.environ.get("DYNO"):
            raise RuntimeError("SECRET_KEY é obrigatório no Heroku")
        app.config["SECRET_KEY"] = os.urandom(32).hex()  # só local: sessões somem a cada reinício
    app.secret_key = app.config["SECRET_KEY"]

    heroku.init_app(app)
    GoogleLogin(app, on_login=on_google_login, after_login="/", after_logout="/")

    # Fotos das notas: S3 em produção; S3_BACKEND=local em desenvolvimento, memory nos testes.
    app.config.setdefault("S3_ALLOWED_TYPES", "png,jpeg,webp")
    app.config.setdefault("S3_IMAGE_MAX_SIDE", 2000)
    S3Uploads(app)
    from . import play_review
    play_review.configure(app)

    from .accounts import bp as accounts_bp
    from .api import api
    from .asaas import webhook as asaas_webhook
    from .nativo import bp as nativo_bp
    from .web import bp as web_bp
    from .whatsapp import webhook
    app.register_blueprint(web_bp)
    app.register_blueprint(nativo_bp)
    app.register_blueprint(api)
    app.register_blueprint(accounts_bp)
    app.register_blueprint(webhook)
    app.register_blueprint(asaas_webhook)

    @app.before_request
    def _review_external_auth_guard():
        # Review sessions may not switch to a production identity or invoke webhooks.
        # They can sign out normally and use another store-review code.
        if play_review.active() and (request.path.startswith(("/webhooks/", "/auth/", "/convite/"))
                                      or request.endpoint in {"google_login.start", "google_login.callback"}):
            raise ApiError(403, "Indisponível no ambiente de revisão.")

    # Domínio próprio: com CANONICAL_HOST (ex.: somoseca.com), www e o endereço herokuapp.com redirecionam
    # para ele. Webhooks (Meta, Asaas) e /healthz ficam de fora: um redirect quebraria o POST deles.
    canonical = os.environ.get("CANONICAL_HOST", "").strip().lower()

    @app.before_request
    def _canonical_host():
        if not canonical or request.host.lower() == canonical:
            return None
        if request.path.startswith("/webhooks/") or request.path == "/healthz":
            return None
        url = f"https://{canonical}{request.full_path if request.query_string else request.path}"
        return redirect(url, code=301 if request.method in ("GET", "HEAD") else 308)

    @app.errorhandler(ApiError)
    def _api_error(exc: ApiError):
        return exc.response()

    @app.errorhandler(413)
    def _too_large(_exc):
        return ApiError(413, "Arquivo grande demais. Envie uma foto de até 10 MB.").response()

    return app
