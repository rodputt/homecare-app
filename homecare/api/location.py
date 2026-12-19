"""Localização: o cuidador compartilha onde está (opcional) e a coordenação vê quem está perto de cada idoso.

A posição ao vivo só é usada enquanto está fresca (LIVE_LOCATION_MAX_AGE_MIN, padrão 2 horas).
Sem ela, vale o endereço do cuidador. O cuidador desliga quando quiser, e a posição é apagada."""
from __future__ import annotations

from datetime import datetime, timezone

from flask import jsonify, request

from heroku_app import get_db

from .. import care, geo
from ..audit import audit
from ..auth import STAFF, current, require_role
from ..http import ApiError, Fields, body, not_found, to_json
from ..scheduling import CAN_COVER
from ..shifts import agency_tz
from ..lines import cats_for, guard_line
from . import api
from .analytics import _team


def _sharing(cur, uid: int) -> dict:
    cur.execute("SELECT share_location, last_seen_at, last_source, last_accuracy_m FROM caregivers "
                "WHERE user_id = %s", (uid,))
    row = cur.fetchone()
    if row is None:
        raise not_found("cuidador")
    row["fresh"] = geo.is_fresh(row["last_seen_at"])
    row["max_age_minutes"] = int(geo.live_max_age().total_seconds() // 60)
    return row


@api.get("/my/location")
@require_role("caregiver")
def my_location():
    with get_db().connection() as conn, conn.cursor() as cur:
        return jsonify(to_json(_sharing(cur, current()["id"])))


@api.post("/my/location")
@require_role("caregiver")
def post_my_location():
    """O app manda {"lat", "lng", "accuracy"} enquanto o cuidador deixa o compartilhamento ligado.

    Com "shift": true é o app nativo acompanhando o plantão em andamento (ios/Eca/ShiftTracker.swift): só vale
    do check-in ao check-out e não liga o compartilhamento, que é uma escolha da pessoa no Perfil."""
    data = body()
    on_shift = data.get("shift") is True
    f = Fields(data)
    f.number("lat", lo=-90, hi=90)
    f.number("lng", lo=-180, hi=180)
    f.integer("accuracy", lo=0, hi=100_000)
    for k in ("lat", "lng"):
        if f.out.get(k) is None and k not in f.errors:
            f.errors[k] = "obrigatório"
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        before = _sharing(cur, me_["id"])
        if on_shift:
            cur.execute("SELECT 1 FROM shifts WHERE caregiver_id = %s AND status = 'in_progress' LIMIT 1", (me_["id"],))
            if cur.fetchone() is None:
                raise ApiError(403, "sem plantão em andamento")   # o app para de enviar
        else:
            cur.execute("UPDATE caregivers SET share_location = true WHERE user_id = %s", (me_["id"],))
        care.update_live_location(cur, me_["id"], f.out["lat"], f.out["lng"], source="app",
                                  accuracy_m=f.out.get("accuracy"))
        if not on_shift and not before["share_location"]:
            audit(cur, me_["agency_id"], me_["id"], "location:share_on", "caregivers", me_["id"])
        return jsonify(to_json(_sharing(cur, me_["id"])))


@api.delete("/my/location")
@require_role("caregiver")
def stop_my_location():
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE caregivers SET share_location = false, last_lat = NULL, last_lng = NULL, "
                    "last_accuracy_m = NULL, last_seen_at = NULL, last_source = NULL WHERE user_id = %s",
                    (me_["id"],))
        audit(cur, me_["agency_id"], me_["id"], "location:share_off", "caregivers", me_["id"])
        return jsonify(to_json(_sharing(cur, me_["id"])))


@api.get("/patients/<int:pid>/nearby")
@require_role(*STAFF)
def nearby(pid: int):
    """Cuidadores ordenados pela distância até o idoso: de onde estão agora (se compartilham) ou de casa.
    ?category=cuidador|tecnico_enfermagem|enfermeiro mostra só quem pode cobrir essa categoria."""
    me_ = current()
    category = request.args.get("category") or None
    if category and category not in CAN_COVER:
        raise ApiError(422, "categoria inválida")
    now = datetime.now(timezone.utc)
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, name, address, lat, lng, geo_source, service_line FROM patients "
                    "WHERE id = %s AND agency_id = %s", (pid, me_["agency_id"]))
        patient = cur.fetchone()
        if patient is None:
            raise not_found("idoso")
        guard_line(patient["service_line"], "cliente")
        tz = agency_tz(cur, me_["agency_id"])
        states = {p["id"]: p["state"] for p in _team(cur, me_["agency_id"], now, tz)["people"]}
        cur.execute("SELECT c.user_id AS id, u.name, c.category, c.address, c.lat, c.lng, c.share_location, "
                    "c.last_lat, c.last_lng, c.last_seen_at, c.last_source, c.last_accuracy_m "
                    "FROM caregivers c JOIN users u ON u.id = c.user_id "
                    "WHERE c.agency_id = %s AND c.active AND u.status <> 'disabled' AND c.category = ANY(%s)",
                    (me_["agency_id"], cats_for(patient["service_line"])))
        people = cur.fetchall()
    out = []
    plat, plng = patient["lat"], patient["lng"]
    for c in people:
        if category and c["category"] not in CAN_COVER[category]:
            continue
        home = geo.distance_m(c["lat"], c["lng"], plat, plng)
        fresh = geo.is_fresh(c["last_seen_at"], now)
        live = geo.distance_m(c["last_lat"], c["last_lng"], plat, plng) if fresh else None
        best = live if live is not None else home
        out.append({
            "caregiver_id": c["id"], "name": c["name"], "category": c["category"],
            "state": states.get(c["id"], "off_hours"),
            "home_km": None if home is None else round(home / 1000, 1),
            "live_km": None if live is None else round(live / 1000, 1),
            "live_minutes_ago": int((now - c["last_seen_at"]).total_seconds() // 60) if fresh else None,
            "live_source": c["last_source"] if fresh else None,
            "distance_km": None if best is None else round(best / 1000, 1),
            "distance_from": None if best is None else ("live" if live is not None else "home"),
            "has_home": c["lat"] is not None,
        })
    order = {"available": 0, "off_hours": 1, "on_shift": 2, "time_off": 3}
    out.sort(key=lambda r: (r["distance_km"] is None, r["distance_km"] or 0, order.get(r["state"], 9), r["name"]))
    return jsonify(to_json({"patient": patient, "located": plat is not None, "caregivers": out,
                            "max_age_minutes": int(geo.live_max_age().total_seconds() // 60)}))
