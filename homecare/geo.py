"""Localização: endereço -> coordenadas, distâncias e frescor da localização ao vivo.

Geocodificação pelo Nominatim (OpenStreetMap), sem chave. A política de uso pede no máximo
1 consulta por segundo e um User-Agent que identifique o app; por isso há trava e cache.
GEOCODER=off desliga (testes, ou quem preferir digitar lat/lng). NOMINATIM_URL aponta para
outra instância. O endereço nunca vai para o log.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

_lock = threading.Lock()
_last_call = [0.0]
_cache: dict[str, tuple[float, float] | None] = {}


def live_max_age() -> timedelta:
    return timedelta(minutes=int(os.environ.get("LIVE_LOCATION_MAX_AGE_MIN", "120")))


def checkin_radius_m() -> int:
    return int(os.environ.get("CHECKIN_RADIUS_M", "300"))


def enabled() -> bool:
    from .play_review import active
    if active():
        return False
    return os.environ.get("GEOCODER", "nominatim").strip().lower() not in ("", "off", "none", "0")


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def distance_m(lat1, lng1, lat2, lng2) -> int | None:
    if None in (lat1, lng1, lat2, lng2):
        return None
    return round(haversine_km(lat1, lng1, lat2, lng2) * 1000)


def is_fresh(seen_at: datetime | None, now: datetime | None = None) -> bool:
    if seen_at is None:
        return False
    return (now or datetime.now(timezone.utc)) - seen_at <= live_max_age()


def _fetch(query: str) -> tuple[float, float] | None:
    base = os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org").rstrip("/")
    params = {"q": query, "format": "jsonv2", "limit": "1", "countrycodes": "br", "accept-language": "pt-BR"}
    site = os.environ.get("BASE_URL", "").strip()
    agent = "Eca-HomeCare/1.0" + (f" (+{site})" if site else "")
    req = urllib.request.Request(f"{base}/search?{urllib.parse.urlencode(params)}", headers={"User-Agent": agent})
    with _lock:
        wait = 1.0 - (time.monotonic() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:  # noqa: S310 - URL fixa ou configurada
                data = json.loads(resp.read().decode("utf-8"))
        finally:
            _last_call[0] = time.monotonic()
    if not data:
        return None
    return float(data[0]["lat"]), float(data[0]["lon"])


def geocode(address: str | None) -> tuple[float, float] | None:
    """Coordenadas do endereço, ou None (não achou, serviço fora ou desligado)."""
    query = " ".join((address or "").split())
    if not query or not enabled():
        return None
    if "brasil" not in query.lower():
        query += ", Brasil"
    if query in _cache:
        return _cache[query]
    try:
        found = _fetch(query)
    except Exception as exc:  # noqa: BLE001 - sem mapa, o cadastro continua
        log.warning("geocodificação indisponível: %s", type(exc).__name__)
        return None
    if len(_cache) > 500:
        _cache.clear()
    _cache[query] = found
    return found


def apply_address(out: dict) -> str | None:
    """Preenche lat/lng/geo_source num cadastro que está sendo salvo. Devolve um aviso, se houver.

    lat/lng digitados ganham do endereço. Endereço novo sem lat/lng: tenta achar no mapa."""
    if out.get("lat") is not None or out.get("lng") is not None:
        if (out.get("lat") is None) != (out.get("lng") is None):
            from .http import ApiError
            raise ApiError(422, "dados inválidos", fields={"lat": "informe latitude e longitude juntas"})
        out["geo_source"] = "manual"
        return None
    for k in ("lat", "lng"):  # campos vazios não apagam a coordenada que já existe
        out.pop(k, None)
    if not out.get("address"):
        return None
    if not enabled():
        return None
    found = geocode(out["address"])
    if found is None:
        return "não encontrei esse endereço no mapa: confira o texto ou informe latitude e longitude"
    out["lat"], out["lng"] = found
    out["geo_source"] = "address"
    return None
