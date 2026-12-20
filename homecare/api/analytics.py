"""Números do painel: equipe, idosos, cobertura da escala, pagamentos e pendências do dia.

Uma única rota para a tela Início não precisar de dez chamadas. Os números de dinheiro só vão
para o admin (a coordenação não mexe em pagamentos)."""
from __future__ import annotations

from datetime import datetime, timedelta

from flask import jsonify

from heroku_app import get_db

from ..auth import STAFF, current, require_role
from ..http import to_json
from ..shifts import agency_tz, local_midnight
from . import api

from ..lines import cats_for, lines_for, view_line  # noqa: E402
from ..scheduling import CATEGORIES, LINES  # noqa: E402
COVERED = ("confirmed", "in_progress", "completed", "approved", "paid")


def _team(cur, agency_id: int, now: datetime, tz, cats=CATEGORIES) -> dict:
    local = now.astimezone(tz)
    weekday, minute = local.isoweekday(), local.hour * 60 + local.minute
    week_start = local_midnight(local.date() - timedelta(days=weekday - 1), tz)
    cur.execute(
        """
        SELECT c.user_id AS id, u.name, c.category, u.status AS user_status, c.max_weekly_minutes,
               EXISTS (SELECT 1 FROM shifts s WHERE s.caregiver_id = c.user_id AND s.status = 'in_progress')
                   AS on_shift,
               EXISTS (SELECT 1 FROM caregiver_time_off t WHERE t.caregiver_id = c.user_id
                       AND t.starts_at <= %(now)s AND t.ends_at > %(now)s) AS off,
               EXISTS (SELECT 1 FROM caregiver_availability a WHERE a.caregiver_id = c.user_id
                       AND a.weekday = %(wd)s AND a.start_minute <= %(min)s AND a.end_minute > %(min)s)
                   AS in_window,
               EXISTS (SELECT 1 FROM caregiver_availability a WHERE a.caregiver_id = c.user_id) AS has_availability,
               COALESCE((SELECT sum(extract(epoch FROM s.ends_at - s.starts_at)) / 60 FROM shifts s
                         WHERE s.caregiver_id = c.user_id AND s.starts_at >= %(ws)s
                           AND s.starts_at < %(ws)s + interval '7 days'
                           AND s.status NOT IN ('cancelled', 'no_show')), 0)::int AS week_minutes
          FROM caregivers c JOIN users u ON u.id = c.user_id
         WHERE c.agency_id = %(ag)s AND c.active AND u.status <> 'disabled' AND c.category = ANY(%(cats)s)
         ORDER BY u.name
        """,
        {"ag": agency_id, "now": now, "wd": weekday, "min": minute, "ws": week_start, "cats": list(cats)})
    people = cur.fetchall()
    for p in people:
        if p["on_shift"]:
            p["state"] = "on_shift"
        elif p["off"]:
            p["state"] = "time_off"
        elif p["in_window"]:
            p["state"] = "available"
        else:
            p["state"] = "off_hours"
        p["week_pct"] = round(100 * p["week_minutes"] / p["max_weekly_minutes"]) if p["max_weekly_minutes"] else 0
    by_cat = {c: sum(1 for p in people if p["category"] == c) for c in cats}
    states = {s: sum(1 for p in people if p["state"] == s) for s in ("on_shift", "available", "time_off", "off_hours")}
    return {
        "total": len(people), "by_category": by_cat, "now": states,
        "invited": sum(1 for p in people if p["user_status"] == "invited"),
        "without_availability": sum(1 for p in people if not p["has_availability"]),
        "people": [{k: p[k] for k in ("id", "name", "category", "state", "week_minutes", "max_weekly_minutes",
                                      "week_pct", "user_status")} for p in people],
    }


def _patients(cur, agency_id: int, today, lines=LINES) -> dict:
    cur.execute(
        """
        SELECT p.id, p.name, p.status, p.service_line,
               EXISTS (SELECT 1 FROM care_plans cp WHERE cp.patient_id = p.id AND cp.valid_from <= %(d)s
                       AND (cp.valid_to IS NULL OR cp.valid_to >= %(d)s)) AS has_plan
          FROM patients p WHERE p.agency_id = %(ag)s AND p.service_line = ANY(%(lines)s) ORDER BY p.name
        """, {"ag": agency_id, "d": today, "lines": list(lines)})
    rows = cur.fetchall()
    active = [r for r in rows if r["status"] == "active"]
    return {
        "total": len(rows),
        "by_status": {s: sum(1 for r in rows if r["status"] == s) for s in ("active", "paused", "discharged")},
        "without_plan": [{"id": r["id"], "name": r["name"]} for r in active if not r["has_plan"]],
        "active_by_line": {line: sum(1 for r in active if r["service_line"] == line) for line in lines},
    }


def _coverage(cur, agency_id: int, now: datetime, tz, cats=CATEGORIES) -> dict:
    today = now.astimezone(tz).date()
    start, end = local_midnight(today, tz), local_midnight(today + timedelta(days=7), tz)
    cur.execute(
        """
        SELECT s.id, s.patient_id, p.name AS patient_name, s.starts_at, s.ends_at, s.status
          FROM shifts s JOIN patients p ON p.id = s.patient_id
         WHERE s.agency_id = %s AND s.starts_at >= %s AND s.starts_at < %s AND s.status <> 'cancelled'
           AND s.required_category = ANY(%s)
        """, (agency_id, start, end, list(cats)))
    rows = cur.fetchall()
    days = []
    for i in range(7):
        d = today + timedelta(days=i)
        mine = [r for r in rows if r["starts_at"].astimezone(tz).date() == d]
        days.append({"date": d, "total": len(mine),
                     "covered": sum(1 for r in mine if r["status"] in COVERED),
                     "offered": sum(1 for r in mine if r["status"] == "offered"),
                     "open": sum(1 for r in mine if r["status"] == "open")})
    by_patient: dict[int, dict] = {}
    for r in rows:
        bp = by_patient.setdefault(r["patient_id"], {"id": r["patient_id"], "name": r["patient_name"],
                                                     "total": 0, "covered": 0})
        bp["total"] += 1
        bp["covered"] += r["status"] in COVERED
    total = len(rows)
    covered = sum(d["covered"] for d in days)
    minutes = sum(int((r["ends_at"] - r["starts_at"]).total_seconds() // 60) for r in rows)
    return {
        "total": total, "covered": covered, "offered": sum(d["offered"] for d in days),
        "open": sum(d["open"] for d in days), "pct": round(100 * covered / total) if total else 100,
        "hours": round(minutes / 60), "days": days,
        "patients": sorted(by_patient.values(), key=lambda b: (b["covered"] / b["total"], b["name"])),
    }


def _today(cur, agency_id: int, now: datetime, tz, cats=CATEGORIES) -> dict:
    today = now.astimezone(tz).date()
    cur.execute(
        """
        SELECT s.status, s.starts_at, s.ends_at, a.check_in_at
          FROM shifts s LEFT JOIN attendances a ON a.shift_id = s.id
         WHERE s.agency_id = %s AND s.starts_at >= %s AND s.starts_at < %s AND s.status <> 'cancelled'
           AND s.required_category = ANY(%s)
        """, (agency_id, local_midnight(today, tz), local_midnight(today + timedelta(days=1), tz), list(cats)))
    rows = cur.fetchall()
    late = [r for r in rows if r["status"] == "confirmed" and r["starts_at"] < now - timedelta(minutes=15)]
    return {"total": len(rows), "in_progress": sum(1 for r in rows if r["status"] == "in_progress"),
            "done": sum(1 for r in rows if r["status"] in ("completed", "approved", "paid")),
            "upcoming": sum(1 for r in rows if r["status"] in ("confirmed", "offered", "open") and r["starts_at"] > now),
            "late": len(late), "no_show": sum(1 for r in rows if r["status"] == "no_show")}


def _last_30(cur, agency_id: int, now: datetime, cats=CATEGORIES) -> dict:
    cur.execute(
        """
        SELECT count(*) FILTER (WHERE status IN ('completed', 'approved', 'paid')) AS done,
               count(*) FILTER (WHERE status = 'no_show') AS no_show,
               COALESCE(sum(extract(epoch FROM ends_at - starts_at)) FILTER
                        (WHERE status IN ('completed', 'approved', 'paid')), 0)::bigint / 3600 AS hours
          FROM shifts WHERE agency_id = %s AND starts_at >= %s AND starts_at < %s AND required_category = ANY(%s)
        """, (agency_id, now - timedelta(days=30), now, list(cats)))
    row = cur.fetchone()
    cur.execute("SELECT count(*) AS n FROM incidents i JOIN shifts s ON s.id = i.shift_id "
                "WHERE s.agency_id = %s AND i.created_at >= %s AND s.required_category = ANY(%s)",
                (agency_id, now - timedelta(days=30), list(cats)))
    row["incidents"] = cur.fetchone()["n"]
    return row


def _incidents(cur, agency_id: int, cats=CATEGORIES) -> dict:
    cur.execute("SELECT i.severity, count(*) AS n FROM incidents i JOIN shifts s ON s.id = i.shift_id "
                "WHERE s.agency_id = %s AND i.resolved_at IS NULL AND s.required_category = ANY(%s) "
                "GROUP BY i.severity", (agency_id, list(cats)))
    by = {r["severity"]: r["n"] for r in cur.fetchall()}
    return {"open": sum(by.values()), "high": by.get("high", 0), "medium": by.get("medium", 0), "low": by.get("low", 0)}


def _payments(cur, agency_id: int, now: datetime, cats=CATEGORIES) -> dict:
    team = "IN (SELECT user_id FROM caregivers WHERE category = ANY(%(cats)s))"
    cur.execute(
        """
        SELECT count(*) FILTER (WHERE status = 'pending') AS pending_n,
               COALESCE(sum(total_cents) FILTER (WHERE status = 'pending'), 0) AS pending_cents,
               count(*) FILTER (WHERE status = 'approved' AND payout_id IS NULL) AS approved_n,
               COALESCE(sum(total_cents) FILTER (WHERE status = 'approved' AND payout_id IS NULL), 0) AS approved_cents
          FROM pay_items WHERE agency_id = %(ag)s AND caregiver_id """ + team, {"ag": agency_id, "cats": list(cats)})
    out = cur.fetchone()
    cur.execute(
        """
        SELECT count(*) FILTER (WHERE status = 'pending') AS to_send_n,
               COALESCE(sum(net_cents) FILTER (WHERE status = 'pending'), 0) AS to_send_cents,
               count(*) FILTER (WHERE status IN ('processing', 'unknown')) AS processing_n,
               count(*) FILTER (WHERE status = 'failed') AS failed_n,
               COALESCE(sum(net_cents) FILTER (WHERE status = 'done' AND paid_at >= %(since)s), 0) AS paid_30d_cents
          FROM payouts WHERE agency_id = %(ag)s AND caregiver_id """ + team, {"since": now - timedelta(days=30), "ag": agency_id, "cats": list(cats)})
    out.update(cur.fetchone())
    cur.execute("SELECT count(*) AS n FROM disputes WHERE agency_id = %(ag)s AND status = 'open' AND opened_by " + team,
                {"ag": agency_id, "cats": list(cats)})
    out["disputes_open"] = cur.fetchone()["n"]
    cur.execute("SELECT count(*) AS n FROM caregivers WHERE agency_id = %s AND active AND pix_key IS NULL "
                "AND category = ANY(%s)", (agency_id, list(cats)))
    out["without_pix"] = cur.fetchone()["n"]
    return out


def _whatsapp(cur, agency_id: int, now: datetime) -> dict:
    cur.execute("SELECT count(*) FILTER (WHERE status = 'failed') AS failed, "
                "count(*) FILTER (WHERE status = 'pending') AS pending "
                "FROM wa_outbox WHERE agency_id = %s AND created_at >= %s", (agency_id, now - timedelta(days=1)))
    return cur.fetchone()


@api.get("/analytics/overview")
@require_role(*STAFF)
def overview():
    """Números da central de quem entrou; o dono vê as duas juntas ou uma só com ?line=care|cleaning."""
    me_ = current()
    ag = me_["agency_id"]
    line = view_line()
    cats = cats_for(line)
    with get_db().connection() as conn, conn.cursor() as cur:
        tz = agency_tz(cur, ag)
        now = datetime.now(tz)
        cur.execute("SELECT count(*) AS n FROM shifts WHERE agency_id = %s AND status IN ('open', 'offered') "
                    "AND starts_at > %s AND starts_at < %s AND required_category = ANY(%s)",
                    (ag, now, now + timedelta(hours=24), cats))
        gaps_24h = cur.fetchone()["n"]
        data = {
            "generated_at": now, "role": me_["role"], "line": line, "staff_line": me_.get("service_line"),
            "team": _team(cur, ag, now, tz, cats), "patients": _patients(cur, ag, now.date(), lines_for(line)),
            "coverage": _coverage(cur, ag, now, tz, cats), "today": _today(cur, ag, now, tz, cats),
            "last_30_days": _last_30(cur, ag, now, cats), "incidents": _incidents(cur, ag, cats),
            "gaps_24h": gaps_24h,
        }
        if not me_.get("service_line"):  # o registro do WhatsApp mistura as centrais: só o dono
            data["whatsapp"] = _whatsapp(cur, ag, now)
        if me_["role"] == "admin":
            data["payments"] = _payments(cur, ag, now, cats)
    return jsonify(to_json(data))
