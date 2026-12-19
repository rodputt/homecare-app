"""Plano de cuidado semanal do idoso. Cada alteração cria uma versão nova a partir de uma data."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from flask import jsonify, request

from heroku_app import get_db

from ..audit import audit
from ..auth import STAFF, current, require_role
from ..http import ApiError, Fields, body, not_found, to_json
from ..lines import check_line, guard_line
from ..scheduling import fmt_hhmm
from ..shifts import agency_tz, generate_shifts, local_midnight, retire_plan_shifts
from . import api

DEFAULT_HORIZON_DAYS = 28


def _plan_json(cur: Any, plan: dict) -> dict:
    cur.execute("SELECT * FROM care_plan_slots WHERE care_plan_id = %s ORDER BY weekday, start_minute, id",
                (plan["id"],))
    plan["slots"] = [{
        "id": s["id"], "weekday": s["weekday"], "start": fmt_hhmm(s["start_minute"]),
        "duration_minutes": s["duration_minutes"], "category": s["required_category"],
        "headcount": s["headcount"], "preferred_caregiver_id": s["preferred_caregiver_id"],
    } for s in cur.fetchall()]
    cur.execute("SELECT id, title, suggested_minute, required, position FROM care_tasks WHERE care_plan_id = %s "
                "ORDER BY position, id", (plan["id"],))
    plan["tasks"] = [{**t, "suggested_time": None if t["suggested_minute"] is None else fmt_hhmm(t["suggested_minute"])}
                     for t in cur.fetchall()]
    for t in plan["tasks"]:
        t.pop("suggested_minute")
    return plan


def _check_patient(cur: Any, agency_id: int, pid: int) -> dict:
    cur.execute("SELECT id, status, service_line FROM patients WHERE id = %s AND agency_id = %s", (pid, agency_id))
    row = cur.fetchone()
    if row is None:
        raise not_found("idoso")
    guard_line(row["service_line"], "cliente")
    return row


@api.get("/patients/<int:pid>/care-plan")
@require_role(*STAFF)
def current_plan(pid: int):
    """O plano vigente na data `on` (padrão: hoje)."""
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        _check_patient(cur, me_["agency_id"], pid)
        on = request.args.get("on")
        day = date.fromisoformat(on) if on else datetime.now(agency_tz(cur, me_["agency_id"])).date()
        cur.execute("SELECT * FROM care_plans WHERE patient_id = %s AND valid_from <= %s "
                    "AND (valid_to IS NULL OR valid_to >= %s) ORDER BY valid_from DESC LIMIT 1", (pid, day, day))
        plan = cur.fetchone()
        if plan is None:
            cur.execute("SELECT * FROM care_plans WHERE patient_id = %s AND valid_from > %s "
                        "ORDER BY valid_from LIMIT 1", (pid, day))
            plan = cur.fetchone()
        if plan is None:
            raise not_found("plano de cuidado")
        return jsonify(to_json(_plan_json(cur, plan)))


@api.get("/patients/<int:pid>/care-plans")
@require_role(*STAFF)
def plan_history(pid: int):
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        _check_patient(cur, me_["agency_id"], pid)
        cur.execute("SELECT * FROM care_plans WHERE patient_id = %s ORDER BY valid_from DESC", (pid,))
        return jsonify(to_json([_plan_json(cur, p) for p in cur.fetchall()]))


def _parse_slots(raw: Any) -> list[dict]:
    if not isinstance(raw, list) or not raw or len(raw) > 100:
        raise ApiError(422, "envie slots: lista com 1 a 100 horários semanais")
    out, errors = [], {}
    for i, s in enumerate(raw):
        f = Fields(s if isinstance(s, dict) else {})
        f.integer("weekday", required=True, lo=1, hi=7)
        f.hhmm("start", required=True)
        f.integer("duration_minutes", required=True, lo=15, hi=1440)
        f.category("category", required=True)
        f.integer("headcount", lo=1, hi=5)
        f.integer("preferred_caregiver_id", lo=1)
        if not f.errors and f.out["start"] >= 1440:
            f.errors["start"] = "início antes de 24:00"
        errors.update({f"slots[{i}].{k}": v for k, v in f.errors.items()})
        out.append(f.out)
    if errors:
        raise ApiError(422, "dados inválidos", fields=errors)
    return out


def _parse_tasks(raw: Any) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 100:
        raise ApiError(422, "tasks: lista de até 100 tarefas")
    out, errors = [], {}
    for i, t in enumerate(raw):
        f = Fields(t if isinstance(t, dict) else {})
        f.text("title", required=True, max_len=200)
        f.hhmm("suggested_time")
        f.boolean("required")
        errors.update({f"tasks[{i}].{k}": v for k, v in f.errors.items()})
        out.append(f.out)
    if errors:
        raise ApiError(422, "dados inválidos", fields=errors)
    return out


@api.post("/patients/<int:pid>/care-plan")
@require_role(*STAFF)
def new_plan(pid: int):
    """Cria uma versão do plano a partir de `valid_from` (padrão: amanhã).

    Exemplo: {"valid_from": "2027-01-04", "slots": [{"weekday": 1, "start": "07:00", "duration_minutes": 720,
    "category": "cuidador"}], "tasks": [{"title": "Medicação oral", "suggested_time": "08:00"}]}

    O plano anterior termina na véspera. Plantões ainda abertos do plano anterior a partir dessa data são
    cancelados; os que já têm cuidador voltam na resposta (`shifts_to_review`) para o coordenador decidir.
    Em seguida, os plantões do novo plano são gerados para os próximos 28 dias.
    """
    data = body()
    f = Fields(data)
    f.day("valid_from")
    f.day("valid_to")
    f.text("notes", max_len=2000)
    f.check()
    slots = _parse_slots(data.get("slots"))
    tasks = _parse_tasks(data.get("tasks"))
    me_ = current()
    agency_id = me_["agency_id"]
    with get_db().connection() as conn, conn.cursor() as cur:
        patient = _check_patient(cur, agency_id, pid)
        if patient["status"] != "active":
            raise ApiError(409, "idoso não está ativo")
        check_line(patient, [s["category"] for s in slots])
        tz = agency_tz(cur, agency_id)
        today = datetime.now(tz).date()
        valid_from = f.out.get("valid_from") or today + timedelta(days=1)
        valid_to = f.out.get("valid_to")
        if valid_from < today:
            raise ApiError(422, "valid_from não pode ser no passado")
        if valid_to and valid_to < valid_from:
            raise ApiError(422, "valid_to antes de valid_from")
        preferred = {s["preferred_caregiver_id"] for s in slots if s.get("preferred_caregiver_id")}
        if preferred:
            cur.execute("SELECT user_id FROM caregivers WHERE agency_id = %s AND user_id = ANY(%s)",
                        (agency_id, list(preferred)))
            missing = preferred - {r["user_id"] for r in cur.fetchall()}
            if missing:
                raise ApiError(422, f"cuidador preferido não encontrado: {sorted(missing)}")

        # Serializa mudanças de plano do mesmo idoso.
        cur.execute("SELECT id FROM patients WHERE id = %s FOR UPDATE", (pid,))
        cur.execute("SELECT * FROM care_plans WHERE patient_id = %s AND (valid_to IS NULL OR valid_to >= %s) "
                    "ORDER BY valid_from", (pid, valid_from))
        overlapping = cur.fetchall()
        if any(p["valid_from"] >= valid_from for p in overlapping):
            raise ApiError(409, "já existe plano começando nesta data ou depois; escolha uma data posterior")
        for p in overlapping:
            cur.execute("UPDATE care_plans SET valid_to = %s WHERE id = %s", (valid_from - timedelta(days=1), p["id"]))
            audit(cur, agency_id, me_["id"], "end_plan", "care_plans", p["id"],
                  before={"valid_to": p["valid_to"]}, after={"valid_to": valid_from - timedelta(days=1)})
        review = retire_plan_shifts(cur, agency_id, [p["id"] for p in overlapping],
                                    local_midnight(valid_from, tz), me_["id"])

        cur.execute("INSERT INTO care_plans (agency_id, patient_id, valid_from, valid_to, notes, created_by) "
                    "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
                    (agency_id, pid, valid_from, valid_to, f.out.get("notes"), me_["id"]))
        plan = cur.fetchone()
        for s in slots:
            cur.execute("INSERT INTO care_plan_slots (care_plan_id, weekday, start_minute, duration_minutes, "
                        "required_category, headcount, preferred_caregiver_id) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        (plan["id"], s["weekday"], s["start"], s["duration_minutes"], s["category"],
                         s.get("headcount") or 1, s.get("preferred_caregiver_id")))
        for i, t in enumerate(tasks):
            cur.execute("INSERT INTO care_tasks (care_plan_id, title, suggested_minute, required, position) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        (plan["id"], t["title"], t.get("suggested_time"), t.get("required", True), i))
        audit(cur, agency_id, me_["id"], "create", "care_plans", plan["id"],
              after={"valid_from": valid_from, "slots": slots, "tasks": tasks})
        created = generate_shifts(cur, agency_id, valid_from, today + timedelta(days=DEFAULT_HORIZON_DAYS),
                                  patient_id=pid)
        result = _plan_json(cur, plan)
        result["shifts_created"] = created
        result["shifts_to_review"] = review
    return jsonify(to_json(result)), 201
