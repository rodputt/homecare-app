"""API JSON em /api/v1. Mesma API para o painel admin, o front-end futuro e o bot do WhatsApp."""
from __future__ import annotations

import logging

from flask import Blueprint, jsonify

from ..http import ApiError, csrf_guard

log = logging.getLogger(__name__)

api = Blueprint("api", __name__, url_prefix="/api/v1")


@api.before_request
def _csrf_guard():
    csrf_guard()


@api.errorhandler(ApiError)
def _api_error(exc: ApiError):
    return exc.response()


@api.errorhandler(404)
def _not_found(_exc):
    return jsonify({"error": "rota não encontrada"}), 404


@api.errorhandler(405)
def _not_allowed(_exc):
    return jsonify({"error": "método não permitido"}), 405


from . import agenda, analytics, billing, care, companion, family, location, messaging, payroll, people, plans, profile, schedule  # noqa: E402,F401  (registram as rotas)
