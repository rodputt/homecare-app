"""Home Care: central de operação de cuidadores e idosos (Flask + PostgreSQL no Heroku)."""
from __future__ import annotations

import os
from datetime import timedelta

from flask import Flask, jsonify, request

from google_login import GoogleLogin
from heroku_app import HerokuApp

from .auth import load_user, on_google_login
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

    from .api import api
    app.register_blueprint(api)

    @app.errorhandler(ApiError)
    def _api_error(exc: ApiError):
        return exc.response()

    @app.get("/")
    def index():
        user = load_user()
        return jsonify({
            "app": "homecare",
            "signed_in": bool(user),
            "user": user,
            "login": "/auth/google",
            "api": "/api/v1",
            "login_error": request.args.get("login"),
        })

    return app
