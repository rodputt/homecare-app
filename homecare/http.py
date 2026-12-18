"""Utilitários da API JSON: erros, leitura e validação do corpo da requisição."""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from flask import jsonify, request

from .scheduling import CATEGORIES, parse_hhmm

PHONE_RE = re.compile(r"^\+[1-9][0-9]{7,14}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_phone(raw: str) -> str | None:
    """'(11) 98888-7777' -> '+5511988887777'. Sem '+', assume Brasil. None se inválido."""
    v = re.sub(r"[\s().-]", "", raw or "")
    if not v.startswith("+"):
        v = "+55" + v.lstrip("0")
    return v if PHONE_RE.match(v) else None


def csrf_guard() -> None:
    """A sessão é um cookie (SameSite=Lax). Para mudanças de estado exigimos JSON, que um formulário de
    outro site não consegue enviar sem preflight, e recusamos Origin de outro host."""
    from urllib.parse import urlsplit

    from flask import current_app
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("Origin")
        if not request.is_json:
            # Upload de foto (multipart) só com Origin do próprio app, que o navegador sempre envia.
            if not (request.mimetype == "multipart/form-data" and origin and origin != "null"):
                raise ApiError(415, "envie Content-Type: application/json")
        if origin and origin != "null":
            allowed = {urlsplit(request.host_url).netloc}
            base = current_app.config.get("BASE_URL")
            if base:
                allowed.add(urlsplit(base).netloc)
            if urlsplit(origin).netloc not in allowed:
                raise ApiError(403, "origem não permitida")


class ApiError(Exception):
    def __init__(self, status: int, message: str, **extra: Any):
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra

    def response(self):
        body = {"error": self.message, **self.extra}
        return jsonify(body), self.status


def not_found(what: str = "registro") -> ApiError:
    return ApiError(404, f"{what} não encontrado")


def body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(400, "envie um objeto JSON")
    return data


class Fields:
    """Lê e valida campos de um dict, acumulando erros para devolver todos de uma vez."""

    def __init__(self, data: dict):
        self.data = data
        self.errors: dict[str, str] = {}
        self.out: dict[str, Any] = {}

    def _get(self, name: str, required: bool) -> Any:
        if name not in self.data or self.data[name] is None or self.data[name] == "":
            if required:
                self.errors[name] = "obrigatório"
            return None
        return self.data[name]

    def has(self, name: str) -> bool:
        return name in self.data

    def text(self, name: str, *, required: bool = False, max_len: int = 500) -> str | None:
        v = self._get(name, required)
        if v is None:
            if self.has(name):
                self.out[name] = None
            return None
        if not isinstance(v, str) or len(v.strip()) > max_len:
            self.errors[name] = f"texto de até {max_len} caracteres"
            return None
        self.out[name] = v.strip()
        return self.out[name]

    def email(self, name: str, *, required: bool = False) -> str | None:
        v = self.text(name, required=required, max_len=254)
        if v is not None:
            v = v.lower()
            if not EMAIL_RE.match(v):
                self.errors[name] = "e-mail inválido"
                return None
            self.out[name] = v
        return v

    def phone(self, name: str, *, required: bool = False) -> str | None:
        v = self.text(name, required=required, max_len=20)
        if v is not None:
            v = normalize_phone(v)
            if v is None:
                self.errors[name] = "telefone inválido (use +55DDDNÚMERO)"
                return None
            self.out[name] = v
        return v

    def integer(self, name: str, *, required: bool = False, lo: int | None = None, hi: int | None = None) -> int | None:
        v = self._get(name, required)
        if v is None:
            if self.has(name):
                self.out[name] = None
            return None
        if isinstance(v, bool) or not isinstance(v, int):
            self.errors[name] = "número inteiro"
            return None
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            self.errors[name] = f"entre {lo} e {hi}"
            return None
        self.out[name] = v
        return v

    def number(self, name: str, *, lo: float, hi: float) -> float | None:
        v = self._get(name, False)
        if v is None:
            if self.has(name):
                self.out[name] = None
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not (lo <= v <= hi):
            self.errors[name] = f"número entre {lo} e {hi}"
            return None
        self.out[name] = float(v)
        return float(v)

    def boolean(self, name: str) -> bool | None:
        v = self._get(name, False)
        if v is None:
            return None
        if not isinstance(v, bool):
            self.errors[name] = "true ou false"
            return None
        self.out[name] = v
        return v

    def choice(self, name: str, options: tuple[str, ...] | list[str], *, required: bool = False) -> str | None:
        v = self._get(name, required)
        if v is None:
            return None
        if v not in options:
            self.errors[name] = "um de: " + ", ".join(options)
            return None
        self.out[name] = v
        return v

    def category(self, name: str, *, required: bool = False) -> str | None:
        return self.choice(name, CATEGORIES, required=required)

    def day(self, name: str, *, required: bool = False) -> date | None:
        v = self._get(name, required)
        if v is None:
            return None
        try:
            d = date.fromisoformat(str(v))
        except ValueError:
            self.errors[name] = "data AAAA-MM-DD"
            return None
        self.out[name] = d
        return d

    def moment(self, name: str, *, required: bool = False) -> datetime | None:
        v = self._get(name, required)
        if v is None:
            return None
        try:
            d = datetime.fromisoformat(str(v))
        except ValueError:
            self.errors[name] = "data e hora ISO 8601 com fuso (ex.: 2027-01-10T08:00:00-03:00)"
            return None
        if d.tzinfo is None:
            self.errors[name] = "inclua o fuso horário (ex.: -03:00)"
            return None
        self.out[name] = d
        return d

    def hhmm(self, name: str, *, required: bool = False) -> int | None:
        v = self._get(name, required)
        if v is None:
            return None
        try:
            m = parse_hhmm(v)
        except ValueError as exc:
            self.errors[name] = str(exc)
            return None
        self.out[name] = m
        return m

    def check(self, prefix: str = "") -> None:
        if self.errors:
            fields = {f"{prefix}{k}": v for k, v in self.errors.items()}
            raise ApiError(422, "dados inválidos", fields=fields)


def query_day(name: str, default: date | None = None) -> date:
    raw = request.args.get(name)
    if not raw:
        if default is None:
            raise ApiError(422, f"parâmetro {name} obrigatório (AAAA-MM-DD)")
        return default
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ApiError(422, f"parâmetro {name} deve ser AAAA-MM-DD") from None


def query_int(name: str) -> int | None:
    raw = request.args.get(name)
    if raw in (None, ""):
        return None
    try:
        return int(raw)
    except ValueError:
        raise ApiError(422, f"parâmetro {name} deve ser número") from None


def to_json(value: Any) -> Any:
    """Converte datas para ISO 8601 em respostas e no audit_log."""
    if isinstance(value, dict):
        return {k: to_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value
