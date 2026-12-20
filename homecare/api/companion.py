"""Companhia: a família pede, acompanha e avalia visitas curtas; a cuidadora diz se faz companhia."""
from __future__ import annotations

from datetime import datetime, time

from flask import jsonify

from heroku_app import get_db

from .. import companion as C
from ..auth import current, require_role
from ..http import ApiError, Fields, body, not_found, to_json
from ..profile import photo_url
from ..shifts import agency_tz, get_shift
from . import api
from .family import _mine, _patients

VISIT_SELECT = (
    "SELECT sh.id, sh.patient_id, sh.starts_at, sh.ends_at, sh.status, sh.purpose, sh.family_note, sh.rating, "
    "sh.rating_note, sh.caregiver_id, u.name AS caregiver_name, c.photo_updated_at "
    "FROM shifts sh LEFT JOIN users u ON u.id = sh.caregiver_id LEFT JOIN caregivers c ON c.user_id = sh.caregiver_id "
)


def _visit(r: dict, now: datetime) -> dict:
    who = r["caregiver_name"] if r["status"] in ("confirmed", "in_progress", "completed", "approved", "paid") else None
    return {"id": r["id"], "patient_id": r["patient_id"], "starts_at": r["starts_at"], "ends_at": r["ends_at"],
            "status": r["status"], "purpose": r["purpose"], "purpose_label": C.label(r["purpose"]),
            "note": r["family_note"], "rating": r["rating"],
            "caregiver": who and {"id": r["caregiver_id"], "name": who,
                                  "photo_url": photo_url({"id": r["caregiver_id"], "photo_updated_at": r["photo_updated_at"]})},
            "can_cancel": r["status"] in ("open", "offered", "confirmed") and r["starts_at"] - now >= C.FAMILY_CANCEL_BEFORE,
            "can_rate": r["status"] in ("completed", "approved", "paid") and r["rating"] is None}


@api.get("/family/companion")
@require_role("family")
def family_companion():
    """Tudo da Companhia para a família: motivos, durações, preço por idoso e as visitas (próximas e recentes)."""
    me_ = current()
    out = []
    with get_db().connection() as conn, conn.cursor() as cur:
        now = datetime.now(agency_tz(cur, me_["agency_id"]))
        for p in _patients(cur, me_["id"]):
            if p["service_line"] != "care":
                continue
            cur.execute("SELECT billing_companion_cents FROM patients WHERE id = %s", (p["id"],))
            price = C.hourly_cents(cur.fetchone())
            cur.execute(VISIT_SELECT + "WHERE sh.patient_id = %s AND sh.purpose IS NOT NULL AND sh.status <> 'cancelled' "
                        "AND sh.starts_at > now() - interval '60 days' ORDER BY sh.starts_at DESC LIMIT 30", (p["id"],))
            visits = [_visit(r, now) for r in cur.fetchall()]
            out.append({"patient_id": p["id"], "patient_name": p["name"], "hourly_cents": price,
                        "upcoming": sorted([v for v in visits if v["ends_at"] > now and v["status"] in
                                            ("open", "offered", "confirmed", "in_progress")], key=lambda v: v["starts_at"]),
                        "past": [v for v in visits if v["status"] in ("completed", "approved", "paid", "no_show")]})
    return jsonify(to_json({"purposes": C.purposes(), "durations": list(C.DURATIONS), "patients": out}))


@api.post("/family/patients/<int:pid>/companion")
@require_role("family")
def family_request_companion(pid: int):
    """{"date": "2026-12-23", "start": "14:00", "minutes": 120, "purpose": "consulta", "note": "..."}"""
    f = Fields(body())
    f.day("date", required=True)
    start = f.hhmm("start", required=True)
    f.integer("minutes", required=True, lo=60, hi=240)
    f.choice("purpose", tuple(C.PURPOSES), required=True)
    f.text("note", max_len=300)
    f.check()
    if start is None or start >= 24 * 60:
        raise ApiError(422, "horário inválido")
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        patient = _mine(cur, pid)
        shift = C.request_visit(cur, patient, me_, f.out["date"], time(start // 60, start % 60), f.out["minutes"],
                                f.out["purpose"], f.out.get("note"))
        cur.execute(VISIT_SELECT + "WHERE sh.id = %s", (shift["id"],))
        visit = _visit(cur.fetchone(), datetime.now(agency_tz(cur, me_["agency_id"])))
    return jsonify(to_json(visit)), 201


def _family_shift(cur, sid: int) -> dict:
    me_ = current()
    shift = get_shift(cur, me_["agency_id"], sid, lock=True)
    if shift["patient_id"] not in {p["id"] for p in _patients(cur, me_["id"])}:
        raise not_found("visita")
    return shift


@api.post("/family/companion/<int:sid>/cancel")
@require_role("family")
def family_cancel_companion(sid: int):
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        C.family_cancel(cur, _family_shift(cur, sid), me_)
    return jsonify({"ok": True})


@api.post("/family/companion/<int:sid>/rating")
@require_role("family")
def family_rate_companion(sid: int):
    """{"stars": 5, "note": "..."}. Nota 3 ou menos vai para a auditoria como alerta para a coordenação."""
    f = Fields(body())
    f.integer("stars", required=True, lo=1, hi=5)
    f.text("note", max_len=300)
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = _family_shift(cur, sid)
        if shift["purpose"] is None:
            raise not_found("visita")
        C.rate(cur, shift, me_, f.out["stars"], f.out.get("note"))
    return jsonify({"ok": True})


@api.get("/my/companion")
@require_role("caregiver")
def my_companion():
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT does_companion, category FROM caregivers WHERE user_id = %s", (current()["id"],))
        row = cur.fetchone()
    if row is None:
        raise not_found("cadastro")
    return jsonify({"does_companion": row["does_companion"], "available": row["category"] != "diarista"})


@api.put("/my/companion")
@require_role("caregiver")
def caregiver_companion():
    """{"enabled": true}: a cuidadora topa (ou deixa de topar) receber convites de companhia."""
    f = Fields(body())
    enabled = f.boolean("enabled")
    if enabled is None:
        f.errors["enabled"] = "obrigatório"
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE caregivers SET does_companion = %s WHERE user_id = %s RETURNING category",
                    (enabled, me_["id"]))
        row = cur.fetchone()
        if row is None:
            raise not_found("cadastro")
        if enabled and row["category"] == "diarista":
            raise ApiError(422, "companhia é feita pela equipe de cuidado")
    return jsonify({"does_companion": enabled})
