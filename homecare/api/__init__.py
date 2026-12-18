"""API JSON em /api/v1. Mesma API para o painel admin, o front-end futuro e o bot do WhatsApp."""
from __future__ import annotations

import logging
from urllib.parse import urlsplit

from flask import Blueprint, current_app, jsonify, request

from ..http import ApiError

log = logging.getLogger(__name__)

api = Blueprint("api", __name__, url_prefix="/api/v1")


@api.before_request
def _csrf_guard():
    """A sessão é um cookie (SameSite=Lax). Para mudanças de estado exigimos JSON, que um formulário de
    outro site não consegue enviar sem preflight, e recusamos Origin de outro host."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        if not request.is_json:
            raise ApiError(415, "envie Content-Type: application/json")
        origin = request.headers.get("Origin")
        if origin and origin != "null":
            allowed = {urlsplit(request.host_url).netloc}
            base = current_app.config.get("BASE_URL")
            if base:
                allowed.add(urlsplit(base).netloc)
            if urlsplit(origin).netloc not in allowed:
                raise ApiError(403, "origem não permitida")


@api.errorhandler(ApiError)
def _api_error(exc: ApiError):
    return exc.response()


@api.errorhandler(404)
def _not_found(_exc):
    return jsonify({"error": "rota não encontrada"}), 404


@api.errorhandler(405)
def _not_allowed(_exc):
    return jsonify({"error": "método não permitido"}), 405


from . import people, plans, schedule  # noqa: E402,F401  (registram as rotas)
