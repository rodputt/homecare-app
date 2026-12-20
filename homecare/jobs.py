"""Rotinas do worker que geram mensagens: lembretes, falta de check-in, buracos e resumo da família.

Todas usam dedupe_key na fila de saída, então rodar de novo não repete mensagem.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .lines import line_of_category
from .messages import enqueue, hhmm, notify_staff, when
from .shifts import transition

NO_CHECKIN_CAREGIVER = timedelta(minutes=15)
NO_CHECKIN_STAFF = timedelta(minutes=30)


def reminders(cur: Any, agency_id: int, tz: ZoneInfo, now: datetime) -> int:
    """Véspera (quando falta mais de 3h) e 2h antes, para plantões confirmados."""
    cur.execute("SELECT sh.id, sh.starts_at, sh.caregiver_id, u.phone, p.name, p.address FROM shifts sh "
                "JOIN users u ON u.id = sh.caregiver_id JOIN patients p ON p.id = sh.patient_id "
                "WHERE sh.agency_id = %s AND sh.status = 'confirmed' AND sh.starts_at > %s AND sh.starts_at <= %s",
                (agency_id, now, now + timedelta(hours=24)))
    n = 0
    for r in cur.fetchall():
        left = r["starts_at"] - now
        tier = "2h" if left <= timedelta(hours=2) else "24h" if left > timedelta(hours=3) else None
        if tier is None:
            continue
        params = {"shift_id": r["id"], "patient": r["name"], "when": when(r["starts_at"], tz),
                  "address": r["address"] or "endereço no app"}
        if enqueue(cur, phone=r["phone"], kind="reminder", params=params, agency_id=agency_id,
                   user_id=r["caregiver_id"], dedupe_key=f"reminder{tier}:{r['id']}", shift_id=r["id"]):
            n += 1
    return n


def missing_checkins(cur: Any, agency_id: int, tz: ZoneInfo, now: datetime) -> dict:
    """15 min sem check-in: avisa o cuidador. 30 min: avisa a coordenação. Fim do plantão sem
    check-in: falta (no_show), que a coordenação pode contestar/corrigir."""
    stats = {"caregiver": 0, "staff": 0, "no_show": 0}
    cur.execute("SELECT sh.*, u.name AS caregiver_name, u.phone, p.name AS patient FROM shifts sh "
                "JOIN users u ON u.id = sh.caregiver_id JOIN patients p ON p.id = sh.patient_id "
                "WHERE sh.agency_id = %s AND sh.status = 'confirmed' AND sh.starts_at < %s FOR UPDATE OF sh",
                (agency_id, now - NO_CHECKIN_CAREGIVER))
    for r in cur.fetchall():
        caregiver_name, phone, patient = r.pop("caregiver_name"), r.pop("phone"), r.pop("patient")
        if r["ends_at"] <= now:
            transition(cur, r, "no_show", None)
            notify_staff(cur, agency_id, f"Falta registrada: {caregiver_name} não fez check-in no plantão com "
                         f"{patient} ({when(r['starts_at'], tz)}). Se foi esquecimento, ajuste no painel.",
                         f"noshow:{r['id']}", line=line_of_category(r["required_category"]))
            stats["no_show"] += 1
            continue
        if enqueue(cur, phone=phone, kind="no_checkin", agency_id=agency_id, user_id=r["caregiver_id"],
                   params={"shift_id": r["id"], "patient": patient, "start": hhmm(r["starts_at"], tz)},
                   dedupe_key=f"nocheckin:{r['id']}", shift_id=r["id"]):
            stats["caregiver"] += 1
        if r["starts_at"] < now - NO_CHECKIN_STAFF:
            stats["staff"] += notify_staff(
                cur, agency_id, f"Sem check-in há 30 min: {caregiver_name} no plantão com {patient} "
                f"(início {hhmm(r['starts_at'], tz)}).", f"nocheckin-staff:{r['id']}",
                line=line_of_category(r["required_category"]))
    return stats


def gap_alerts(cur: Any, agency_id: int, tz: ZoneInfo, now: datetime) -> int:
    """Plantão sem cuidador confirmado a menos de 24h e a menos de 6h do início."""
    cur.execute("SELECT sh.id, sh.starts_at, sh.status, sh.required_category, p.name FROM shifts sh JOIN patients p ON p.id = sh.patient_id "
                "WHERE sh.agency_id = %s AND sh.status IN ('open', 'offered') AND sh.starts_at > %s "
                "AND sh.starts_at <= %s ORDER BY sh.starts_at", (agency_id, now, now + timedelta(hours=24)))
    n = 0
    for r in cur.fetchall():
        tier = "6h" if r["starts_at"] - now <= timedelta(hours=6) else "24h"
        state = "convocação sem resposta" if r["status"] == "offered" else "sem ninguém escalado"
        n += notify_staff(cur, agency_id, f"Buraco a menos de {tier[:-1]}h: {r['name']}, "
                          f"{when(r['starts_at'], tz)} ({state}).", f"gap{tier}:{r['id']}",
                          line=line_of_category(r["required_category"]))
    return n


def family_summaries(cur: Any, agency_id: int, tz: ZoneInfo, now: datetime) -> int:
    """Resumo do dia para os familiares que pediram, a partir das 20h (agencies.settings.summary_hour)."""
    cur.execute("SELECT settings FROM agencies WHERE id = %s", (agency_id,))
    hour = int((cur.fetchone()["settings"] or {}).get("summary_hour", 20))
    local = now.astimezone(tz)
    if local.hour < hour:
        return 0
    day0 = datetime.combine(local.date(), datetime.min.time(), tzinfo=tz)
    cur.execute("SELECT c.id, c.phone, c.name, p.id AS patient_id, p.name AS patient FROM patient_contacts c "
                "JOIN patients p ON p.id = c.patient_id WHERE p.agency_id = %s AND p.status = 'active' "
                "AND c.receives_daily_summary AND c.consent_at IS NOT NULL AND c.phone IS NOT NULL", (agency_id,))
    n = 0
    for c in cur.fetchall():
        cur.execute("SELECT sh.id, sh.starts_at, sh.ends_at, sh.status, u.name FROM shifts sh "
                    "LEFT JOIN users u ON u.id = sh.caregiver_id WHERE sh.patient_id = %s AND sh.starts_at >= %s "
                    "AND sh.starts_at < %s AND sh.status IN ('in_progress', 'completed', 'approved', 'paid') "
                    "ORDER BY sh.starts_at", (c["patient_id"], day0, day0 + timedelta(days=1)))
        shifts = cur.fetchall()
        if not shifts:
            continue
        ids = [s["id"] for s in shifts]
        cur.execute("SELECT count(*) AS n FROM task_completions WHERE shift_id = ANY(%s)", (ids,))
        tasks = cur.fetchone()["n"]
        cur.execute("SELECT body FROM care_notes WHERE shift_id = ANY(%s) AND body IS NOT NULL "
                    "ORDER BY created_at DESC LIMIT 2", (ids,))
        notes = [r["body"][:160] for r in cur.fetchall()]
        cur.execute("SELECT count(*) AS n FROM incidents WHERE shift_id = ANY(%s)", (ids,))
        incidents = cur.fetchone()["n"]
        parts = [f"{s['name'] or 'equipe'} das {hhmm(s['starts_at'], tz)} às {hhmm(s['ends_at'], tz)}" for s in shifts]
        text = f"Hoje: {'; '.join(parts)}. {tasks} tarefas do plano feitas."
        if notes:
            text += " Notas: " + " | ".join(notes)
        if incidents:
            text += f" {incidents} ocorrência(s) registrada(s); a coordenação acompanha."
        if enqueue(cur, phone=c["phone"], kind="family_summary", params={"patient": c["patient"], "text": text},
                   agency_id=agency_id, dedupe_key=f"summary:{c['id']}:{local.date().isoformat()}"):
            n += 1
    return n
