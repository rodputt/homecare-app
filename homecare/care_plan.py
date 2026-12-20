"""Versão nova do plano semanal do idoso: usada pela coordenação (api/plans.py) e pela família (agenda.py)."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .audit import audit
from .http import ApiError
from .shifts import generate_shifts, local_midnight, retire_plan_shifts

DEFAULT_HORIZON_DAYS = 28


def create_version(cur: Any, agency_id: int, pid: int, actor_id: int, *, valid_from: date, valid_to: date | None,
                   notes: str | None, slots: list[dict], tasks: list[dict], tz: ZoneInfo, today: date,
                   action: str = "create") -> tuple[dict, list[dict], int]:
    """Termina o plano anterior na véspera de `valid_from`, cancela os plantões ainda abertos dele e devolve os que
    já têm alguém (para quem chamou decidir), cria o plano novo e gera os plantões dos próximos 28 dias.

    `slots`: weekday, start (minutos), duration_minutes, category, headcount, preferred_caregiver_id.
    Devolve (plano, plantões com alguém escalado do plano antigo, plantões criados)."""
    # Serializa mudanças de plano do mesmo idoso.
    cur.execute("SELECT id FROM patients WHERE id = %s FOR UPDATE", (pid,))
    cur.execute("SELECT * FROM care_plans WHERE patient_id = %s AND (valid_to IS NULL OR valid_to >= %s) "
                "ORDER BY valid_from", (pid, valid_from))
    overlapping = cur.fetchall()
    if any(p["valid_from"] >= valid_from for p in overlapping):
        raise ApiError(409, "já existe plano começando nesta data ou depois; escolha uma data posterior")
    for p in overlapping:
        cur.execute("UPDATE care_plans SET valid_to = %s WHERE id = %s", (valid_from - timedelta(days=1), p["id"]))
        audit(cur, agency_id, actor_id, "end_plan", "care_plans", p["id"],
              before={"valid_to": p["valid_to"]}, after={"valid_to": valid_from - timedelta(days=1)})
    review = retire_plan_shifts(cur, agency_id, [p["id"] for p in overlapping],
                                local_midnight(valid_from, tz), actor_id)

    cur.execute("INSERT INTO care_plans (agency_id, patient_id, valid_from, valid_to, notes, created_by) "
                "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *", (agency_id, pid, valid_from, valid_to, notes, actor_id))
    plan = cur.fetchone()
    for s in slots:
        cur.execute("INSERT INTO care_plan_slots (care_plan_id, weekday, start_minute, duration_minutes, "
                    "required_category, headcount, preferred_caregiver_id) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (plan["id"], s["weekday"], s["start"], s["duration_minutes"], s["category"],
                     s.get("headcount") or 1, s.get("preferred_caregiver_id")))
    for i, t in enumerate(tasks):
        cur.execute("INSERT INTO care_tasks (care_plan_id, title, suggested_minute, required, position) "
                    "VALUES (%s, %s, %s, %s, %s)", (plan["id"], t["title"], t.get("suggested_time"), t.get("required", True), i))
    audit(cur, agency_id, actor_id, action, "care_plans", plan["id"],
          after={"valid_from": valid_from, "slots": slots, "tasks": tasks})
    created = generate_shifts(cur, agency_id, valid_from, today + timedelta(days=DEFAULT_HORIZON_DAYS), patient_id=pid)
    return plan, review, created
