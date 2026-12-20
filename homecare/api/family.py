"""Portal da família (Eça Família): quem contrata quer saber se tem alguém lá e como foi o dia.

A família vê só os idosos de quem é contato (patient_contacts.user_id), só o nome de quem cuida
e a linha do tempo do dia em linguagem de casa, e as faturas a pagar. Nada de telefone,
valor de salário ou dados de outros idosos."""
from __future__ import annotations

from datetime import datetime, timedelta

from flask import jsonify

from heroku_app import get_db

from ..auth import current, require_role
from ..http import ApiError, to_json
from ..profile import photo_url
from ..shifts import agency_tz, local_midnight
from . import api

DONE = ("completed", "approved", "paid")


def _patients(cur, user_id: int) -> list[dict]:
    cur.execute("SELECT p.id, p.name, p.agency_id, pc.relation FROM patient_contacts pc JOIN patients p ON p.id = pc.patient_id "
                "WHERE pc.user_id = %s AND p.status <> 'discharged' ORDER BY p.name", (user_id,))
    return cur.fetchall()


def _day(cur, patient: dict, tz, now: datetime) -> dict:
    today = now.astimezone(tz).date()
    start, end = local_midnight(today, tz), local_midnight(today + timedelta(days=1), tz)
    cur.execute(
        "SELECT sh.id, sh.starts_at, sh.ends_at, sh.status, u.name AS caregiver_name, a.check_in_at, a.check_out_at "
        "FROM shifts sh LEFT JOIN users u ON u.id = sh.caregiver_id LEFT JOIN attendances a ON a.shift_id = sh.id "
        "WHERE sh.patient_id = %s AND sh.status <> 'cancelled' AND sh.starts_at < %s AND sh.ends_at > %s "
        "ORDER BY sh.starts_at", (patient["id"], end, start))
    shifts = cur.fetchall()
    here = next((s for s in shifts if s["status"] == "in_progress"), None)
    events = []
    for s in shifts:
        if s["check_in_at"]:
            events.append({"at": s["check_in_at"], "kind": "chegada", "text": f"{s['caregiver_name']} chegou"})
        if s["check_out_at"]:
            events.append({"at": s["check_out_at"], "kind": "saida", "text": f"{s['caregiver_name']} encerrou o plantão"})
    ids = [s["id"] for s in shifts]
    if ids:
        cur.execute("SELECT tc.done_at AS at, ct.title FROM task_completions tc JOIN care_tasks ct ON ct.id = tc.task_id "
                    "WHERE tc.shift_id = ANY(%s)", (ids,))
        events += [{"at": r["at"], "kind": "tarefa", "text": r["title"]} for r in cur.fetchall()]
        cur.execute("SELECT created_at AS at, body FROM care_notes WHERE shift_id = ANY(%s) AND body IS NOT NULL", (ids,))
        events += [{"at": r["at"], "kind": "nota", "text": r["body"]} for r in cur.fetchall()]
        cur.execute("SELECT created_at AS at, severity FROM incidents WHERE shift_id = ANY(%s)", (ids,))
        events += [{"at": r["at"], "kind": "ocorrencia",
                    "text": "A equipe registrou uma ocorrência e a coordenação foi avisada"} for r in cur.fetchall()]
    events.sort(key=lambda e: e["at"])
    cur.execute("SELECT sh.starts_at, sh.ends_at, u.name AS caregiver_name FROM shifts sh LEFT JOIN users u ON u.id = sh.caregiver_id "
                "WHERE sh.patient_id = %s AND sh.status IN ('confirmed', 'offered', 'open') AND sh.starts_at > %s "
                "ORDER BY sh.starts_at LIMIT 1", (patient["id"], now))
    nxt = cur.fetchone()
    if nxt and not nxt["caregiver_name"]:
        nxt["caregiver_name"] = None
    return {"here": here and {k: here[k] for k in ("caregiver_name", "check_in_at", "ends_at")},
            "today_shifts": len(shifts), "events": events, "next": nxt}


def _week(cur, patient: dict, tz, now: datetime) -> dict:
    today = now.astimezone(tz).date()
    monday = today - timedelta(days=today.isoweekday() - 1)
    start, end = local_midnight(monday, tz), local_midnight(monday + timedelta(days=7), tz)
    cur.execute("SELECT sh.status, sh.starts_at, u.id AS caregiver_id, u.name AS caregiver_name, c.category, "
                "c.photo_updated_at, c.profile_done_at FROM shifts sh LEFT JOIN users u ON u.id = sh.caregiver_id "
                "LEFT JOIN caregivers c ON c.user_id = sh.caregiver_id "
                "WHERE sh.patient_id = %s AND sh.status <> 'cancelled' AND sh.starts_at >= %s AND sh.starts_at < %s",
                (patient["id"], start, end))
    rows = cur.fetchall()
    past = [r for r in rows if r["starts_at"] < now]
    cur.execute("SELECT count(*) AS n FROM incidents i JOIN shifts sh ON sh.id = i.shift_id "
                "WHERE sh.patient_id = %s AND i.created_at >= %s", (patient["id"], start))
    return {"from": monday, "to": monday + timedelta(days=6),
            "done": sum(1 for r in past if r["status"] in DONE or r["status"] == "in_progress"),
            "planned_so_far": len(past), "planned_week": len(rows),
            "incidents": cur.fetchone()["n"],
            "caregivers": sorted({r["caregiver_name"].split()[0] for r in rows if r["caregiver_name"]}),
            # Quem cuida nesta semana, com foto: a família toca e vê o perfil (entrevista) da pessoa.
            "team": _team(rows)}


def _team(rows: list[dict]) -> list[dict]:
    seen: dict[int, dict] = {}
    for r in rows:
        if r["caregiver_id"] and r["caregiver_id"] not in seen:
            seen[r["caregiver_id"]] = {"id": r["caregiver_id"], "name": r["caregiver_name"], "category": r["category"],
                                       "photo_url": photo_url({"id": r["caregiver_id"], "photo_updated_at": r["photo_updated_at"]}),
                                       "has_profile": r["profile_done_at"] is not None}
    return sorted(seen.values(), key=lambda t: t["name"])


@api.get("/family/overview")
@require_role("family")
def family_overview():
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        pats = _patients(cur, me_["id"])
        if not pats:
            raise ApiError(404, "sua conta ainda não está ligada a nenhum idoso; fale com a coordenação")
        tz = agency_tz(cur, me_["agency_id"])
        now = datetime.now(tz)
        out = [{"id": p["id"], "name": p["name"], "relation": p["relation"],
                "day": _day(cur, p, tz, now), "week": _week(cur, p, tz, now)} for p in pats]
    return jsonify(to_json({"name": me_["name"], "patients": out, "generated_at": now}))


@api.get("/family/invoices")
@require_role("family")
def family_invoices():
    """Faturas emitidas para os idosos da família: link de pagamento do Asaas e Pix copia e cola.
    Rascunhos e canceladas não aparecem."""
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        ids = [p["id"] for p in _patients(cur, me_["id"])]
        cur.execute(
            "SELECT i.id, i.patient_id, p.name AS patient_name, i.starts_on, i.ends_on, i.minutes, i.amount_cents, "
            "i.due_date, i.status, i.invoice_url, i.pix_payload, i.paid_at "
            "FROM invoices i JOIN patients p ON p.id = i.patient_id "
            "WHERE i.patient_id = ANY(%s) AND i.status IN ('pending', 'overdue', 'paid', 'refunded') "
            "ORDER BY (i.status IN ('pending', 'overdue')) DESC, i.due_date DESC LIMIT 24", (ids,))
        rows = cur.fetchall()
    return jsonify(to_json({"invoices": rows}))
