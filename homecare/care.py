"""Execução do plantão: check-in, check-out, tarefas, notas e ocorrências.

Usado pela API (app e painel) e pelo bot do WhatsApp, com as mesmas regras.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from . import geo
from .audit import audit
from .http import ApiError
from .lines import line_of_category
from .messages import enqueue, hhmm, notify_staff
from .shifts import agency_tz, transition

EARLY_CHECKIN = timedelta(minutes=30)
LATE_CHECKOUT = timedelta(hours=4)


def _own_shift(shift: dict, actor: dict) -> None:
    if actor["role"] == "caregiver" and shift["caregiver_id"] != actor["id"]:
        raise ApiError(403, "este plantão é de outra pessoa")


def current_shift_for(cur: Any, caregiver_id: int, now: datetime | None = None) -> dict | None:
    """O plantão em andamento do cuidador, ou o confirmado mais próximo de começar (até 30 min antes)."""
    now = now or datetime.now(timezone.utc)
    cur.execute("SELECT * FROM shifts WHERE caregiver_id = %s AND status = 'in_progress' ORDER BY starts_at LIMIT 1",
                (caregiver_id,))
    row = cur.fetchone()
    if row:
        return row
    cur.execute("SELECT * FROM shifts WHERE caregiver_id = %s AND status = 'confirmed' AND starts_at - %s <= %s "
                "AND ends_at > %s ORDER BY starts_at LIMIT 1", (caregiver_id, EARLY_CHECKIN, now, now))
    return cur.fetchone()


def check_in(cur: Any, shift: dict, actor: dict, *, method: str, lat: float | None = None,
             lng: float | None = None, at: datetime | None = None, reason: str | None = None) -> dict:
    _own_shift(shift, actor)
    now = datetime.now(timezone.utc)
    when = at or now
    if at and actor["role"] == "caregiver":
        raise ApiError(403, "só a coordenação ajusta horário")
    if at and not reason:
        raise ApiError(422, "ajuste de horário precisa de motivo")
    if shift["status"] != "confirmed":
        raise ApiError(409, f"plantão {shift['status']}: check-in só em plantão confirmado")
    if not at and not (shift["starts_at"] - EARLY_CHECKIN <= now <= shift["ends_at"]):
        raise ApiError(409, "check-in só a partir de 30 minutos antes do início e até o fim do plantão")
    cur.execute(
        "INSERT INTO attendances (shift_id, check_in_at, check_in_lat, check_in_lng, method, adjusted_by, adjust_reason) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (shift_id) DO UPDATE SET check_in_at = EXCLUDED.check_in_at, "
        "check_in_lat = EXCLUDED.check_in_lat, check_in_lng = EXCLUDED.check_in_lng, method = EXCLUDED.method, "
        "adjusted_by = EXCLUDED.adjusted_by, adjust_reason = EXCLUDED.adjust_reason",
        (shift["id"], when, lat, lng, method, actor["id"] if at else None, reason))
    dist = _record_distance(cur, shift, "check_in", lat, lng, actor)
    done = transition(cur, shift, "in_progress", actor["id"])
    done["distance_m"] = dist
    return done


def check_out(cur: Any, shift: dict, actor: dict, *, method: str, lat: float | None = None,
              lng: float | None = None, at: datetime | None = None, reason: str | None = None) -> dict:
    _own_shift(shift, actor)
    now = datetime.now(timezone.utc)
    when = at or now
    if at and actor["role"] == "caregiver":
        raise ApiError(403, "só a coordenação ajusta horário")
    if at and not reason:
        raise ApiError(422, "ajuste de horário precisa de motivo")
    if shift["status"] != "in_progress":
        raise ApiError(409, f"plantão {shift['status']}: check-out só depois do check-in")
    cur.execute("SELECT check_in_at FROM attendances WHERE shift_id = %s", (shift["id"],))
    att = cur.fetchone()
    if att is None or when <= att["check_in_at"]:
        raise ApiError(409, "check-out precisa ser depois do check-in")
    if not at and now > shift["ends_at"] + LATE_CHECKOUT:
        raise ApiError(409, "check-out muito depois do fim: peça ajuste à coordenação")
    cur.execute("UPDATE attendances SET check_out_at = %s, check_out_lat = %s, check_out_lng = %s, "
                "adjusted_by = coalesce(%s, adjusted_by), adjust_reason = coalesce(%s, adjust_reason) WHERE shift_id = %s",
                (when, lat, lng, actor["id"] if at else None, reason, shift["id"]))
    dist = _record_distance(cur, shift, "check_out", lat, lng, actor)
    done = transition(cur, shift, "completed", actor["id"])
    done["distance_m"] = dist
    from .payroll import create_pay_item  # fase 3: o plantão realizado vira valor a pagar
    create_pay_item(cur, done)
    return done


def _record_distance(cur: Any, shift: dict, which: str, lat: float | None, lng: float | None,
                     actor: dict) -> int | None:
    """Guarda a distância entre o celular e a casa do idoso; a posição também vira a localização ao vivo."""
    if lat is None or lng is None:
        return None
    cur.execute("SELECT lat, lng FROM patients WHERE id = %s", (shift["patient_id"],))
    p = cur.fetchone()
    dist = geo.distance_m(lat, lng, p["lat"], p["lng"])
    cur.execute(f"UPDATE attendances SET {which}_distance_m = %s WHERE shift_id = %s", (dist, shift["id"]))
    if actor["role"] == "caregiver":
        update_live_location(cur, actor["id"], lat, lng, source="checkin")
    return dist


def update_live_location(cur: Any, caregiver_id: int, lat: float, lng: float, *, source: str,
                         accuracy_m: int | None = None) -> None:
    cur.execute("UPDATE caregivers SET last_lat = %s, last_lng = %s, last_accuracy_m = %s, last_seen_at = now(), "
                "last_source = %s WHERE user_id = %s", (lat, lng, accuracy_m, source, caregiver_id))


def set_location(cur: Any, shift: dict, lat: float, lng: float, actor: dict) -> None:
    """Localização enviada pelo WhatsApp logo depois do check-in ou do check-out."""
    sid = shift["id"]
    cur.execute("SELECT check_in_lat, check_out_at, check_out_lat FROM attendances WHERE shift_id = %s", (sid,))
    att = cur.fetchone()
    if att is None:
        return
    if att["check_out_at"] is None and att["check_in_lat"] is None:
        cur.execute("UPDATE attendances SET check_in_lat = %s, check_in_lng = %s WHERE shift_id = %s", (lat, lng, sid))
        _record_distance(cur, shift, "check_in", lat, lng, actor)
    elif att["check_out_at"] is not None and att["check_out_lat"] is None:
        cur.execute("UPDATE attendances SET check_out_lat = %s, check_out_lng = %s WHERE shift_id = %s",
                    (lat, lng, sid))
        _record_distance(cur, shift, "check_out", lat, lng, actor)


def shift_tasks(cur: Any, shift: dict) -> list[dict]:
    """Tarefas do plano que gerou o plantão; plantão avulso usa o plano vigente do idoso naquele dia."""
    if shift["slot_id"]:
        cur.execute("SELECT care_plan_id FROM care_plan_slots WHERE id = %s", (shift["slot_id"],))
        row = cur.fetchone()
    else:
        day = shift["starts_at"].astimezone(agency_tz(cur, shift["agency_id"])).date()
        cur.execute("SELECT id AS care_plan_id FROM care_plans WHERE patient_id = %s AND valid_from <= %s "
                    "AND (valid_to IS NULL OR valid_to >= %s) ORDER BY valid_from DESC LIMIT 1",
                    (shift["patient_id"], day, day))
        row = cur.fetchone()
    if row is None:
        return []
    cur.execute(
        "SELECT t.id, t.title, t.suggested_minute, t.required, tc.done_at FROM care_tasks t "
        "LEFT JOIN task_completions tc ON tc.task_id = t.id AND tc.shift_id = %s "
        "WHERE t.care_plan_id = %s ORDER BY t.position, t.id", (shift["id"], row["care_plan_id"]))
    rows = cur.fetchall()
    for r in rows:
        m = r.pop("suggested_minute")
        r["suggested_time"] = None if m is None else f"{m // 60:02d}:{m % 60:02d}"
    return rows


def complete_task(cur: Any, shift: dict, task_id: int, actor: dict, note: str | None = None) -> None:
    _own_shift(shift, actor)
    if shift["status"] != "in_progress":
        raise ApiError(409, "tarefas só durante o plantão (depois do check-in)")
    if task_id not in {t["id"] for t in shift_tasks(cur, shift)}:
        raise ApiError(404, "tarefa não pertence a este plantão")
    cur.execute("INSERT INTO task_completions (shift_id, task_id, note) VALUES (%s, %s, %s) "
                "ON CONFLICT (shift_id, task_id) DO NOTHING", (shift["id"], task_id, note))


def add_note(cur: Any, shift: dict, actor: dict, *, body: str | None, photo_key: str | None = None,
             source: str = "app") -> dict:
    _own_shift(shift, actor)
    if shift["status"] not in ("in_progress", "completed") and actor["role"] == "caregiver":
        raise ApiError(409, "notas só durante ou logo depois do plantão")
    if not body and not photo_key:
        raise ApiError(422, "escreva a nota ou envie uma foto")
    cur.execute("INSERT INTO care_notes (shift_id, author_id, body, photo_key, source) VALUES (%s, %s, %s, %s, %s) "
                "RETURNING *", (shift["id"], actor["id"], body, photo_key, source))
    return cur.fetchone()


def add_incident(cur: Any, shift: dict, actor: dict, *, severity: str, description: str) -> dict:
    _own_shift(shift, actor)
    cur.execute("INSERT INTO incidents (shift_id, reported_by, severity, description) VALUES (%s, %s, %s, %s) "
                "RETURNING *", (shift["id"], actor["id"], severity, description))
    inc = cur.fetchone()
    tz = agency_tz(cur, shift["agency_id"])
    cur.execute("SELECT name FROM patients WHERE id = %s", (shift["patient_id"],))
    patient = cur.fetchone()["name"]
    label = {"low": "baixa", "medium": "média", "high": "ALTA"}[severity]
    text = (f"Ocorrência ({label}) com {patient} às {hhmm(inc['created_at'], tz)}, registrada por "
            f"{actor['name']}: {description[:500]}")
    notify_staff(cur, shift["agency_id"], text, f"incident:{inc['id']}", line=line_of_category(shift["required_category"]))
    if severity == "high":
        cur.execute("SELECT id, phone FROM patient_contacts WHERE patient_id = %s AND is_responsible "
                    "AND consent_at IS NOT NULL AND phone IS NOT NULL", (shift["patient_id"],))
        for c in cur.fetchall():
            enqueue(cur, phone=c["phone"], kind="staff_alert", params={"text": text}, agency_id=shift["agency_id"],
                    dedupe_key=f"incident:{inc['id']}:c{c['id']}", shift_id=shift["id"])
    cur.execute("UPDATE incidents SET notified_at = now() WHERE id = %s", (inc["id"],))
    audit(cur, shift["agency_id"], actor["id"], "incident", "shifts", shift["id"], after=inc)
    return inc
