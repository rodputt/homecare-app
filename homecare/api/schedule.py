"""Agenda semanal, buracos de cobertura e ações sobre plantões."""
from __future__ import annotations

from datetime import datetime, timedelta

from flask import jsonify, request

from heroku_app import get_db

from ..audit import audit
from ..auth import STAFF, current, require_role
from ..http import ApiError, Fields, body, query_day, query_int, to_json
from ..lines import cats_for, check_line, guard_line, view_line
from ..shifts import (agency_tz, assign, cancel, candidates, generate_shifts, get_shift, local_midnight,
                      record_response, release)
from . import api

SHIFT_SELECT = (
    "SELECT sh.id, sh.patient_id, p.name AS patient_name, sh.starts_at, sh.ends_at, sh.required_category, "
    "sh.caregiver_id, u.name AS caregiver_name, sh.status, sh.cancel_reason, sh.slot_id, sh.purpose, sh.family_note, "
    "sh.rating "
    "FROM shifts sh JOIN patients p ON p.id = sh.patient_id LEFT JOIN users u ON u.id = sh.caregiver_id "
)
MAX_RANGE_DAYS = 62


@api.get("/schedule")
@require_role(*STAFF, "caregiver")
def schedule():
    """Plantões entre `from` e `to` (datas locais, inclusive; padrão: esta semana).
    Filtros: patient_id, caregiver_id, include_cancelled=1. O cuidador só vê os próprios plantões."""
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        tz = agency_tz(cur, me_["agency_id"])
        today = datetime.now(tz).date()
        monday = today - timedelta(days=today.isoweekday() - 1)
        start = query_day("from", monday)
        end = query_day("to", start + timedelta(days=6))
        if end < start or (end - start).days > MAX_RANGE_DAYS:
            raise ApiError(422, f"intervalo de 0 a {MAX_RANGE_DAYS} dias")
        sql = (SHIFT_SELECT + "WHERE sh.agency_id = %s AND sh.starts_at >= %s AND sh.starts_at < %s "
               "AND sh.required_category = ANY(%s)")
        params: list = [me_["agency_id"], local_midnight(start, tz), local_midnight(end + timedelta(days=1), tz),
                        cats_for(None if me_["role"] == "caregiver" else view_line())]
        caregiver_id = me_["id"] if me_["role"] == "caregiver" else query_int("caregiver_id")
        if caregiver_id is not None:
            sql += " AND sh.caregiver_id = %s"
            params.append(caregiver_id)
        patient_id = query_int("patient_id")
        if patient_id is not None:
            sql += " AND sh.patient_id = %s"
            params.append(patient_id)
        if request.args.get("include_cancelled") != "1":
            sql += " AND sh.status <> 'cancelled'"
        cur.execute(sql + " ORDER BY sh.starts_at, p.name, sh.id", params)
        rows = cur.fetchall()
    days: dict[str, list] = {}
    for r in rows:
        days.setdefault(r["starts_at"].astimezone(tz).date().isoformat(), []).append(r)
    return jsonify(to_json({"from": start, "to": end, "timezone": str(tz), "days": days,
                            "total": len(rows)}))


@api.get("/schedule/gaps")
@require_role(*STAFF)
def gaps():
    """Plantões sem cuidador confirmado, do mais urgente para o menos: abertos e convocações pendentes.
    `urgency`: critical (< 6h), high (< 24h), medium (< 72h), low."""
    me_ = current()
    days = query_int("days") or 14
    if not 1 <= days <= MAX_RANGE_DAYS:
        raise ApiError(422, f"days entre 1 e {MAX_RANGE_DAYS}")
    with get_db().connection() as conn, conn.cursor() as cur:
        tz = agency_tz(cur, me_["agency_id"])
        now = datetime.now(tz)
        cur.execute(SHIFT_SELECT + "WHERE sh.agency_id = %s AND sh.status IN ('open', 'offered') "
                    "AND sh.starts_at > %s AND sh.starts_at < %s AND sh.required_category = ANY(%s) "
                    "ORDER BY sh.starts_at", (me_["agency_id"], now, now + timedelta(days=days), cats_for(view_line())))
        rows = cur.fetchall()
    for r in rows:
        hours = (r["starts_at"] - now).total_seconds() / 3600
        r["hours_until"] = round(hours, 1)
        r["urgency"] = "critical" if hours < 6 else "high" if hours < 24 else "medium" if hours < 72 else "low"
    return jsonify(to_json(rows))


@api.post("/schedule/generate")
@require_role("admin")
def generate():
    """Gera os plantões que faltam para os próximos `days` dias (padrão 28). O worker faz isso todo dia;
    esta rota serve para forçar depois de uma mudança grande."""
    f = Fields(body())
    f.integer("days", lo=1, hi=90)
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        today = datetime.now(agency_tz(cur, me_["agency_id"])).date()
        created = generate_shifts(cur, me_["agency_id"], today, today + timedelta(days=f.out.get("days") or 28))
    return jsonify({"shifts_created": created})


# --------------------------------------------------------------------------- plantão

def _shift_detail(cur, agency_id: int, shift_id: int) -> dict:
    cur.execute(SHIFT_SELECT + "WHERE sh.agency_id = %s AND sh.id = %s", (agency_id, shift_id))
    row = cur.fetchone()
    cur.execute("SELECT o.id, o.caregiver_id, u.name AS caregiver_name, o.channel, o.sent_at, o.expires_at, "
                "o.response, o.responded_at FROM shift_offers o JOIN users u ON u.id = o.caregiver_id "
                "WHERE o.shift_id = %s ORDER BY o.id", (shift_id,))
    row["offers"] = cur.fetchall()
    return row


@api.get("/shifts/<int:sid>")
@require_role(*STAFF, "caregiver")
def shift_detail(sid: int):
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = get_shift(cur, me_["agency_id"], sid)
        if me_["role"] == "caregiver" and shift["caregiver_id"] != me_["id"]:
            raise ApiError(403, "plantão de outra pessoa")
        return jsonify(to_json(_shift_detail(cur, me_["agency_id"], sid)))


@api.get("/shifts/<int:sid>/candidates")
@require_role(*STAFF)
def shift_candidates(sid: int):
    """Todos os cuidadores ativos: elegíveis primeiro (com score e motivos), depois os bloqueados."""
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = get_shift(cur, me_["agency_id"], sid)
        return jsonify(candidates(cur, shift))


@api.post("/shifts/<int:sid>/assign")
@require_role(*STAFF)
def assign_shift(sid: int):
    """{"caregiver_id": 7, "confirmed": false, "channel": "app"}. Sem `confirmed`, cria convocação pendente.
    `confirmed: true` registra que o cuidador já aceitou (por telefone, por exemplo).
    Para passar por cima de um bloqueio: "force": true e "reason" (só admin)."""
    f = Fields(body())
    f.integer("caregiver_id", required=True, lo=1)
    f.boolean("confirmed")
    f.choice("channel", ("app", "phone", "admin", "whatsapp"))
    f.boolean("force")
    f.text("reason", max_len=300)
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = get_shift(cur, me_["agency_id"], sid, lock=True)
        _, warnings = assign(cur, shift, f.out["caregiver_id"], me_, confirmed=bool(f.out.get("confirmed")),
                             channel=f.out.get("channel") or "admin", force=bool(f.out.get("force")),
                             reason=f.out.get("reason"))
        detail = _shift_detail(cur, me_["agency_id"], sid)
    detail["warnings"] = warnings
    return jsonify(to_json(detail))


@api.post("/shifts/<int:sid>/response")
@require_role(*STAFF, "caregiver")
def offer_response(sid: int):
    """Resposta à convocação: {"accepted": true}. O cuidador responde a própria; a equipe pode registrar
    uma resposta dada por telefone (channel "phone")."""
    f = Fields(body())
    accepted = f.boolean("accepted")
    f.choice("channel", ("app", "phone", "whatsapp"))
    if accepted is None:
        f.errors["accepted"] = "obrigatório"
    f.check()
    me_ = current()
    channel = f.out.get("channel") or "app"
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = get_shift(cur, me_["agency_id"], sid, lock=True)
        record_response(cur, shift, accepted, me_, channel)
        return jsonify(to_json(_shift_detail(cur, me_["agency_id"], sid)))


@api.post("/shifts/<int:sid>/release")
@require_role(*STAFF)
def release_shift(sid: int):
    f = Fields(body())
    f.text("reason", required=True, max_len=300)
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = get_shift(cur, me_["agency_id"], sid, lock=True)
        release(cur, shift, me_, f.out["reason"])
        return jsonify(to_json(_shift_detail(cur, me_["agency_id"], sid)))


@api.post("/shifts/<int:sid>/cancel")
@require_role(*STAFF)
def cancel_shift(sid: int):
    f = Fields(body())
    f.text("reason", required=True, max_len=300)
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = get_shift(cur, me_["agency_id"], sid, lock=True)
        cancel(cur, shift, me_, f.out["reason"])
        return jsonify(to_json(_shift_detail(cur, me_["agency_id"], sid)))


@api.post("/shifts")
@require_role(*STAFF)
def create_extra_shift():
    """Plantão avulso, fora do plano semanal: {"patient_id", "starts_at", "ends_at", "category"}."""
    f = Fields(body())
    f.integer("patient_id", required=True, lo=1)
    f.moment("starts_at", required=True)
    f.moment("ends_at", required=True)
    f.category("category", required=True)
    f.check()
    if f.out["ends_at"] <= f.out["starts_at"]:
        raise ApiError(422, "ends_at deve ser depois de starts_at")
    if f.out["ends_at"] - f.out["starts_at"] > timedelta(hours=24):
        raise ApiError(422, "plantão de no máximo 24h")
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, service_line FROM patients WHERE id = %s AND agency_id = %s AND status = 'active'",
                    (f.out["patient_id"], me_["agency_id"]))
        patient = cur.fetchone()
        if patient is None:
            raise ApiError(404, "idoso ativo não encontrado")
        guard_line(patient["service_line"], "cliente")
        check_line(patient, [f.out["category"]])
        cur.execute("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category) "
                    "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                    (me_["agency_id"], f.out["patient_id"], f.out["starts_at"], f.out["ends_at"], f.out["category"]))
        sid = cur.fetchone()["id"]
        audit(cur, me_["agency_id"], me_["id"], "create_extra", "shifts", sid, after=f.out)
        return jsonify(to_json(_shift_detail(cur, me_["agency_id"], sid))), 201
