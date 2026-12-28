"""Isolated Play Store reviewer workspace. Never use the operating schema for Google review.

The schema is deliberately the sole search_path (no public fallback); background workers
continue using the normal database. Review codes are separate, high-entropy, environment-
supplied secrets. Off until provisioned and enabled explicitly.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from urllib.parse import urlsplit, parse_qsl, urlencode

from flask import current_app, g, has_request_context, session

SCHEMA = "eca_play_review"
FLAG = "eca_play_review"
ROLES = {
    "caregiver": ("PLAY_REVIEW_CAREGIVER_CODE", "ana@homecare.test", "caregiver", "/app"),
    "family": ("PLAY_REVIEW_FAMILY_CODE", "familia@homecare.test", "family", "/familia"),
    "staff": ("PLAY_REVIEW_STAFF_CODE", "admin@homecare.test", "admin", "/painel"),
    "cleaner": ("PLAY_REVIEW_CLEANER_CODE", "lia@homecare.test", "caregiver", "/app"),
    "client": ("PLAY_REVIEW_CLIENT_CODE", "cliente@homecare.test", "family", "/familia"),
}


def active() -> bool:
    return bool(has_request_context() and (session.get(FLAG) or getattr(g, FLAG, False)))


def schema_url(url: str) -> str:
    parts = urlsplit(url)
    params = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != "options"]
    params.append(("options", f"-csearch_path={SCHEMA}"))
    return f"{parts.scheme}://{parts.netloc}{parts.path}?{urlencode(params)}"


def enabled(app=None) -> bool:
    app = app or current_app
    return bool(app.config.get("PLAY_REVIEW_ENABLED", os.getenv("PLAY_REVIEW_ENABLED", "") == "1"))


def configure(app) -> None:
    if not enabled(app):
        return
    from heroku_app import Database, database_url
    from s3_uploads import LocalStorage, Settings, _local_blueprint
    from pathlib import Path

    app.extensions["eca_play_review_db"] = Database(schema_url(database_url()), pool_size=2)
    # Separate root AND signing secret; review uploads never resolve operating files.
    secret = hmac.new(str(app.secret_key).encode(), b"eca-play-review-storage", hashlib.sha256).hexdigest()
    storage = LocalStorage(Settings(backend="local", prefix="play-review"), Path(app.instance_path) / "play-review", secret)
    app.extensions["eca_play_review_storage"] = storage
    if "s3_uploads_local" not in app.blueprints:
        app.register_blueprint(_local_blueprint())


def database():
    from .http import ApiError
    db = current_app.extensions.get("eca_play_review_db")
    if db is None:
        # A review cookie must NEVER fall through into the live database.
        raise ApiError(503, "Ambiente de revisão indisponível.")
    return db


def match_code(given: str):
    """Only registered reviewer codes; never accept a weak/blank or duplicated secret."""
    if not enabled() or len(given) < 24:
        return None
    from .nativo import _code
    apple = _code(os.getenv("REVIEW_CODE", ""))
    if apple and hmac.compare_digest(given.encode(), apple.encode()):
        return None
    matches = []
    for key, (env_key, email, role, path) in ROLES.items():
        expected = _code(os.getenv(env_key, ""))
        if len(expected) >= 24 and hmac.compare_digest(given.encode(), expected.encode()):
            matches.append((email, role, path))
    return matches[0] if len(matches) == 1 else None
