"""Agenda da família: ver as próximas duas semanas, mudar a rotina, pedir plantão extra e cancelar com antecedência.
A coordenação liga e desliga por idoso (patients.family_schedules) e acompanha o que as famílias mexeram."""
from __future__ import annotations

from datetime import datetime, time, timedelta

from flask import jsonify

from heroku_app import get_db

from .. import agenda as A
from ..auth import STAFF, current, require_role
from ..http import ApiError, Fields, body, not_found, query_int, to_json
from ..shifts import agency_tz, get_shift
from . import api
from .family import _mine, _patients


def _patient(cur, pid: int) -> dict:
    _mine(cur, pid)  # 404 se a família não é contato dele
    cur.execute("SELECT id, agency_id, name, service_line, status, family_schedules FROM patients WHERE id = %s", (pid,))
    return cur.fetchone()


def _rules() -> dict:
    return {"extra_durations": list(A.EXTRA_DURATIONS), "extra_notice_hours": int(A.EXTRA_NOTICE.total_seconds() // 3600),
            "cancel_notice_hours": int(A.CANCEL_NOTICE.total_seconds() // 3600), "routine_notice_days": A.ROUTINE_NOTICE_DAYS,
            "routine_min": A.ROUTINE_MIN, "routine_max": A.ROUTINE_MAX}


@api.get("/family/agenda")
@require_role("family")
def family_agenda():
    """Para cada idoso da família: se ela pode mexer na agenda, os plantões dos próximos 14 dias, a rotina da semana
    (com o que só a coordenação muda travado) e quem pode ser escolhido como preferido."""
    me_ = current()
    out = []
    with get_db().connection() as conn, conn.cursor() as cur:
        now = datetime.now(agency_tz(cur, me_["agency_id"]))
        for p in _patients(cur, me_["id"]):
            pat = _patient(cur, p["id"])
            item = {"patient_id": pat["id"], "patient_name": pat["name"], "line": pat["service_line"],
                    "enabled": A.enabled(pat), "shifts": A.agenda(cur, pat, now)}
            if item["enabled"]:
                item["routine"] = A.routine(cur, pat, now)
                item["team"] = A.team_options(cur, pat, now)
            out.append(item)
    return jsonify(to_json({"patients": out, "rules": _rules(), "generated_at": now}))


@api.post("/family/patients/<int:pid>/shifts")
@require_role("family")
def family_extra_shift(pid: int):
    """Plantão extra de cuidador: {"date": "2026-12-27", "start": "08:00", "minutes": 360, "note": "..."}.
    A Dona Claudia já convida a pessoa mais indicada; sem ninguém livre, o plantão fica aberto para a central."""
    f = Fields(body())
    f.day("date", required=True)
    start = f.hhmm("start", required=True)
    f.integer("minutes", required=True, lo=60, hi=720)
    f.text("note", max_len=300)
    f.check()
    if start is None or start >= 24 * 60:
        raise ApiError(422, "horário inválido")
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        pat = _patient(cur, pid)
        shift = A.request_extra(cur, pat, me_, f.out["date"], time(start // 60, start % 60), f.out["minutes"],
                                f.out.get("note"))
        now = datetime.now(agency_tz(cur, me_["agency_id"]))
        row = next((s for s in A.agenda(cur, pat, now) if s["id"] == shift["id"]), None)
    return jsonify(to_json(row or {"id": shift["id"], "status": shift["status"]})), 201


@api.post("/family/shifts/<int:sid>/cancel")
@require_role("family")
def family_cancel_shift(sid: int):
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = get_shift(cur, me_["agency_id"], sid, lock=True)
        if shift["patient_id"] not in {p["id"] for p in _patients(cur, me_["id"])}:
            raise not_found("plantão")
        A.family_cancel(cur, shift, _patient(cur, shift["patient_id"]), me_)
    return jsonify({"ok": True})


@api.put("/family/patients/<int:pid>/routine")
@require_role("family")
def family_routine(pid: int):
    """Rotina nova da semana (só os plantões de cuidador; enfermagem continua como está):
    {"valid_from": "2026-12-28", "slots": [{"weekday": 1, "start": "08:00", "duration_minutes": 480,
    "preferred_caregiver_id": 12}]}"""
    data = body()
    f = Fields(data)
    f.day("valid_from")
    f.check()
    raw = data.get("slots")
    if not isinstance(raw, list):
        raise ApiError(422, "envie slots: a lista de plantões da semana")
    slots, errors = [], {}
    for i, s in enumerate(raw[:A.MAX_ROUTINE_SLOTS + 1]):
        g = Fields(s if isinstance(s, dict) else {})
        g.integer("weekday", required=True, lo=1, hi=7)
        g.hhmm("start", required=True)
        g.integer("duration_minutes", required=True, lo=15, hi=1440)
        g.integer("preferred_caregiver_id", lo=1)
        if not g.errors and g.out["start"] >= 1440:
            g.errors["start"] = "início antes de 24:00"
        errors.update({f"slots[{i}].{k}": v for k, v in g.errors.items()})
        slots.append(g.out)
    if errors:
        raise ApiError(422, "dados inválidos", fields=errors)
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        result = A.save_routine(cur, _patient(cur, pid), me_, slots, f.out.get("valid_from"))
    return jsonify(to_json(result))


@api.get("/family-activity")
@require_role(*STAFF)
def family_activity():
    """O que as famílias mudaram na agenda nos últimos `days` dias (padrão 7)."""
    me_ = current()
    days = query_int("days") or 7
    if not 1 <= days <= 60:
        raise ApiError(422, "days entre 1 e 60")
    with get_db().connection() as conn, conn.cursor() as cur:
        rows = A.activity(cur, me_["agency_id"], datetime.now(agency_tz(cur, me_["agency_id"])) - timedelta(days=days))
    return jsonify(to_json({"items": rows}))
