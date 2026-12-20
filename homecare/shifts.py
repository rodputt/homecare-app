"""Serviços de plantão: geração a partir do plano, candidatos, atribuição e mudanças de status.

Toda mudança de status passa por transition(), que valida o caminho e grava no audit_log.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import psycopg

from . import geo
from .audit import audit
from .http import ApiError
from .scheduling import (CAN_COVER, CandidateInfo, ShiftInfo, Slot, Window, expand_slots, rank_candidates,
                         check_candidate, week_bounds)

# Caminhos permitidos. Plantão com check-in (in_progress em diante) nunca volta para cancelado:
# só pode ser contestado, e a contestação tem trilha própria.
TRANSITIONS: dict[str, frozenset[str]] = {
    "open": frozenset({"offered", "confirmed", "cancelled"}),
    "offered": frozenset({"open", "confirmed", "cancelled"}),
    "confirmed": frozenset({"open", "in_progress", "cancelled", "no_show"}),
    "in_progress": frozenset({"completed", "disputed"}),
    "completed": frozenset({"approved", "disputed"}),
    "approved": frozenset({"paid", "disputed"}),
    "paid": frozenset(),
    "cancelled": frozenset({"disputed"}),
    "no_show": frozenset({"disputed"}),
    "disputed": frozenset({"completed", "approved", "cancelled"}),
}

ACTIVE_STATUSES = ("offered", "confirmed", "in_progress", "completed", "approved", "paid", "disputed")
DONE_STATUSES = ("completed", "approved", "paid")
MIN_NOTICE = timedelta(days=3)  # CLT art. 452-A, § 1º: convocação com pelo menos três dias corridos


def agency_tz(cur: Any, agency_id: int) -> ZoneInfo:
    cur.execute("SELECT timezone FROM agencies WHERE id = %s", (agency_id,))
    row = cur.fetchone()
    return ZoneInfo(row["timezone"] if row else "America/Sao_Paulo")


def get_shift(cur: Any, agency_id: int, shift_id: int, *, lock: bool = False) -> dict:
    cur.execute("SELECT * FROM shifts WHERE id = %s AND agency_id = %s" + (" FOR UPDATE" if lock else ""),
                (shift_id, agency_id))
    row = cur.fetchone()
    if row is None:
        raise ApiError(404, "plantão não encontrado")
    from .lines import guard_category
    guard_category(row["required_category"], "plantão")
    return row


def transition(cur: Any, shift: dict, new_status: str, actor_id: int | None, **fields: Any) -> dict:
    old = shift["status"]
    if new_status != old and new_status not in TRANSITIONS[old]:
        raise ApiError(409, f"plantão {old} não pode passar para {new_status}")
    sets = ["status = %s", "updated_at = now()"]
    params: list[Any] = [new_status]
    for k, v in fields.items():
        if k not in ("caregiver_id", "cancel_reason"):
            raise ValueError(k)
        sets.append(f"{k} = %s")
        params.append(v)
    params.append(shift["id"])
    try:
        cur.execute(f"UPDATE shifts SET {', '.join(sets)} WHERE id = %s RETURNING *", params)
    except psycopg.errors.ExclusionViolation:
        raise ApiError(409, "o cuidador já tem outro plantão nesse horário") from None
    after = cur.fetchone()
    audit(cur, shift["agency_id"], actor_id, f"shift:{old}->{new_status}", "shifts", shift["id"],
          before={"status": old, "caregiver_id": shift["caregiver_id"]},
          after={"status": new_status, "caregiver_id": after["caregiver_id"], **fields})
    return after


# --------------------------------------------------------------------------- geração

def generate_shifts(cur: Any, agency_id: int, start: date, end: date, *, patient_id: int | None = None) -> int:
    """Cria os plantões que faltam entre start e end (inclusive). Idempotente: o índice único
    (slot_id, starts_at, seq) faz uma segunda execução não inserir nada."""
    tz = agency_tz(cur, agency_id)
    today = datetime.now(tz).date()
    start = max(start, today)
    if end < start:
        return 0
    sql = (
        "SELECT s.*, p.valid_from, p.valid_to, p.patient_id FROM care_plan_slots s "
        "JOIN care_plans p ON p.id = s.care_plan_id JOIN patients pt ON pt.id = p.patient_id "
        "WHERE p.agency_id = %s AND pt.status = 'active' AND p.valid_from <= %s "
        "AND (p.valid_to IS NULL OR p.valid_to >= %s)"
    )
    params: list[Any] = [agency_id, end, start]
    if patient_id is not None:
        sql += " AND p.patient_id = %s"
        params.append(patient_id)
    cur.execute(sql, params)
    rows = cur.fetchall()
    patient_of = {r["id"]: r["patient_id"] for r in rows}
    slots = [Slot(r["id"], r["weekday"], r["start_minute"], r["duration_minutes"], r["required_category"],
                  r["headcount"], r["valid_from"], r["valid_to"]) for r in rows]
    now = datetime.now(tz)
    created = 0
    for occ in expand_slots(slots, start, end, tz):
        if occ.starts_at <= now:
            continue
        cur.execute(
            "INSERT INTO shifts (agency_id, patient_id, slot_id, seq, starts_at, ends_at, required_category) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (slot_id, starts_at, seq) WHERE slot_id IS NOT NULL DO NOTHING",
            (agency_id, patient_of[occ.slot_id], occ.slot_id, occ.seq, occ.starts_at, occ.ends_at,
             occ.required_category),
        )
        created += cur.rowcount
    return created


def retire_plan_shifts(cur: Any, agency_id: int, plan_ids: list[int], from_moment: datetime,
                       actor_id: int | None) -> list[dict]:
    """Plano alterado: cancela os plantões ainda abertos do plano antigo a partir de `from_moment` e
    devolve os que já têm cuidador, para o coordenador decidir o que fazer com eles."""
    if not plan_ids:
        return []
    cur.execute(
        "SELECT sh.* FROM shifts sh JOIN care_plan_slots s ON s.id = sh.slot_id "
        "WHERE s.care_plan_id = ANY(%s) AND sh.agency_id = %s AND sh.starts_at >= %s "
        "AND sh.status IN ('open', 'offered', 'confirmed') ORDER BY sh.starts_at FOR UPDATE OF sh",
        (plan_ids, agency_id, from_moment))
    review = []
    for sh in cur.fetchall():
        if sh["status"] == "open":
            transition(cur, sh, "cancelled", actor_id, cancel_reason="plano de cuidado alterado")
        else:
            review.append(sh)
    return review


# --------------------------------------------------------------------------- candidatos

# Plantão que começa dentro deste prazo usa a localização ao vivo para medir a distância.
LIVE_WINDOW = timedelta(hours=3)


def _shift_info(cur: Any, shift: dict) -> ShiftInfo:
    cur.execute("SELECT lat, lng FROM patients WHERE id = %s", (shift["patient_id"],))
    p = cur.fetchone()
    preferred = None
    if shift["slot_id"]:
        cur.execute("SELECT preferred_caregiver_id FROM care_plan_slots WHERE id = %s", (shift["slot_id"],))
        row = cur.fetchone()
        preferred = row and row["preferred_caregiver_id"]
    soon = shift["starts_at"] - datetime.now(shift["starts_at"].tzinfo) <= LIVE_WINDOW
    return ShiftInfo(shift["starts_at"], shift["ends_at"], shift["required_category"],
                     p["lat"], p["lng"], preferred, use_live=soon, companion=shift.get("purpose") is not None)


def load_candidates(cur: Any, shift: dict, tz: ZoneInfo, caregiver_ids: list[int] | None = None) -> list[CandidateInfo]:
    agency_id = shift["agency_id"]
    w0, w1 = week_bounds(shift["starts_at"], tz)
    lo, hi = w0 - timedelta(days=2), w1 + timedelta(days=2)
    # Só profissionais da mesma linha (diarista nunca aparece num plantão de cuidado, e o inverso).
    from .lines import cats_for, line_of_category
    sql = ("SELECT c.*, u.name FROM caregivers c JOIN users u ON u.id = c.user_id "
           "WHERE c.agency_id = %s AND u.status <> 'disabled' AND c.category = ANY(%s)")
    params: list[Any] = [agency_id, cats_for(line_of_category(shift["required_category"]))]
    if caregiver_ids is not None:
        sql += " AND c.user_id = ANY(%s)"
        params.append(caregiver_ids)
    cur.execute(sql, params)
    cgs = cur.fetchall()
    ids = [c["user_id"] for c in cgs]
    if not ids:
        return []
    avail: dict[int, list[Window]] = defaultdict(list)
    cur.execute("SELECT * FROM caregiver_availability WHERE caregiver_id = ANY(%s)", (ids,))
    for r in cur.fetchall():
        avail[r["caregiver_id"]].append(Window(r["weekday"], r["start_minute"], r["end_minute"]))
    off: dict[int, list] = defaultdict(list)
    cur.execute("SELECT * FROM caregiver_time_off WHERE caregiver_id = ANY(%s) AND ends_at > %s AND starts_at < %s",
                (ids, lo, hi))
    for r in cur.fetchall():
        off[r["caregiver_id"]].append((r["starts_at"], r["ends_at"]))
    busy: dict[int, list] = defaultdict(list)
    same_home: dict[int, set] = defaultdict(set)
    cur.execute("SELECT caregiver_id, patient_id, starts_at, ends_at FROM shifts WHERE caregiver_id = ANY(%s) "
                "AND id <> %s AND status = ANY(%s) AND ends_at > %s AND starts_at < %s",
                (ids, shift["id"], list(ACTIVE_STATUSES), lo, hi))
    for r in cur.fetchall():
        busy[r["caregiver_id"]].append((r["starts_at"], r["ends_at"]))
        if r["patient_id"] == shift["patient_id"] and w0 <= r["starts_at"] < w1:
            same_home[r["caregiver_id"]].add(r["starts_at"].astimezone(tz).date())
    cur.execute("SELECT caregiver_id, count(*) AS n FROM shifts WHERE patient_id = %s AND caregiver_id = ANY(%s) "
                "AND status = ANY(%s) GROUP BY caregiver_id", (shift["patient_id"], ids, list(DONE_STATUSES)))
    visits = {r["caregiver_id"]: r["n"] for r in cur.fetchall()}
    return [
        CandidateInfo(
            caregiver_id=c["user_id"], name=c["name"], category=c["category"], active=c["active"],
            lat=c["lat"], lng=c["lng"],
            live_lat=c["last_lat"] if geo.is_fresh(c["last_seen_at"]) else None,
            live_lng=c["last_lng"] if geo.is_fresh(c["last_seen_at"]) else None,
            max_weekly_minutes=c["max_weekly_minutes"],
            max_daily_minutes=c["max_daily_minutes"], min_rest_minutes=c["min_rest_minutes"],
            availability=avail[c["user_id"]], time_off=off[c["user_id"]], shifts=busy[c["user_id"]],
            past_visits_to_patient=visits.get(c["user_id"], 0),
            days_at_patient=same_home[c["user_id"]],
            does_companion=c["does_companion"],
        )
        for c in cgs
    ]


def candidates(cur: Any, shift: dict) -> list[dict]:
    tz = agency_tz(cur, shift["agency_id"])
    info = _shift_info(cur, shift)
    return [v.as_dict() for v in rank_candidates(info, load_candidates(cur, shift, tz), tz)]


# --------------------------------------------------------------------------- atribuição

def next_business_day(moment: datetime) -> datetime:
    d = moment + timedelta(days=1)
    while d.isoweekday() > 5:
        d += timedelta(days=1)
    return d


def assign(cur: Any, shift: dict, caregiver_id: int, actor: dict, *, confirmed: bool, channel: str,
           force: bool = False, reason: str | None = None) -> tuple[dict, list[str]]:
    """Escala um cuidador. Sem `confirmed`, vira convocação pendente (prazo de resposta: um dia útil).
    `force` permite passar por cima dos bloqueios (só admin, com motivo, registrado na auditoria)."""
    if shift["status"] not in ("open", "offered"):
        raise ApiError(409, f"plantão {shift['status']}: libere o plantão antes de escalar outra pessoa")
    tz = agency_tz(cur, shift["agency_id"])
    found = load_candidates(cur, shift, tz, [caregiver_id])
    if not found:
        raise ApiError(404, "cuidador não encontrado")
    verdict = check_candidate(_shift_info(cur, shift), found[0], tz)
    if not verdict.eligible:
        if not force:
            raise ApiError(409, "cuidador não pode assumir este plantão", blockers=verdict.blockers)
        if actor["role"] != "admin" or not reason:
            raise ApiError(403, "só o admin pode forçar, e precisa informar o motivo", blockers=verdict.blockers)

    warnings: list[str] = list(verdict.blockers)
    now = datetime.now(tz)
    if shift["starts_at"] - now < MIN_NOTICE:
        warnings.append("convocação com menos de 3 dias de antecedência (CLT art. 452-A): "
                        "registre o aceite expresso do cuidador")
    cur.execute("UPDATE shift_offers SET response = 'withdrawn', responded_at = now() "
                "WHERE shift_id = %s AND response = 'pending'", (shift["id"],))
    cur.execute(
        "INSERT INTO shift_offers (shift_id, caregiver_id, channel, expires_at, response, responded_at, recorded_by) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (shift["id"], caregiver_id, channel, None if confirmed else next_business_day(now),
         "accepted" if confirmed else "pending", now if confirmed else None, actor["id"]))
    offer_id = cur.fetchone()["id"]
    new = transition(cur, shift, "confirmed" if confirmed else "offered", actor["id"], caregiver_id=caregiver_id)
    if not confirmed:
        # A convocação vai pelo WhatsApp (o cuidador também pode responder pelo app).
        from .messages import enqueue, offer_params
        cur.execute("SELECT phone FROM users WHERE id = %s", (caregiver_id,))
        enqueue(cur, phone=cur.fetchone()["phone"], kind="offer", params=offer_params(cur, offer_id, tz),
                agency_id=shift["agency_id"], user_id=caregiver_id, dedupe_key=f"offer:{offer_id}",
                shift_id=shift["id"], offer_id=offer_id)
    if verdict.blockers:
        audit(cur, shift["agency_id"], actor["id"], "shift:force_assign", "shifts", shift["id"],
              after={"caregiver_id": caregiver_id, "blockers": verdict.blockers, "reason": reason})
    return new, warnings


def record_response(cur: Any, shift: dict, accepted: bool, actor: dict, channel: str) -> dict:
    if shift["status"] != "offered":
        raise ApiError(409, "não há convocação pendente neste plantão")
    cur.execute("SELECT * FROM shift_offers WHERE shift_id = %s AND response = 'pending' "
                "ORDER BY id DESC LIMIT 1 FOR UPDATE", (shift["id"],))
    offer = cur.fetchone()
    if offer is None:  # pragma: no cover - status offered sempre tem convocação pendente
        raise ApiError(409, "não há convocação pendente neste plantão")
    if actor["role"] == "caregiver" and offer["caregiver_id"] != actor["id"]:
        raise ApiError(403, "esta convocação é de outra pessoa")
    cur.execute("UPDATE shift_offers SET response = %s, responded_at = now(), channel = %s, recorded_by = %s "
                "WHERE id = %s", ("accepted" if accepted else "declined", channel, actor["id"], offer["id"]))
    if accepted:
        return transition(cur, shift, "confirmed", actor["id"])
    return transition(cur, shift, "open", actor["id"], caregiver_id=None)


def release(cur: Any, shift: dict, actor: dict, reason: str) -> dict:
    """Tira o cuidador do plantão e o devolve para a fila de buracos."""
    if shift["status"] not in ("offered", "confirmed"):
        raise ApiError(409, f"plantão {shift['status']} não pode ser liberado")
    cur.execute("UPDATE shift_offers SET response = 'withdrawn', responded_at = now() "
                "WHERE shift_id = %s AND response = 'pending'", (shift["id"],))
    audit(cur, shift["agency_id"], actor["id"], "shift:release", "shifts", shift["id"],
          after={"reason": reason, "caregiver_id": shift["caregiver_id"]})
    return transition(cur, shift, "open", actor["id"], caregiver_id=None)


def cancel(cur: Any, shift: dict, actor: dict, reason: str) -> dict:
    cur.execute("UPDATE shift_offers SET response = 'withdrawn', responded_at = now() "
                "WHERE shift_id = %s AND response = 'pending'", (shift["id"],))
    return transition(cur, shift, "cancelled", actor["id"], cancel_reason=reason)


def local_midnight(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=tz)
