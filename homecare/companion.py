"""Companhia (fase 1, modelo "Pals" da Papa): visita curta pedida pela família, feita por uma cuidadora do
cadastro que topou fazer companhia (caregivers.does_companion).

A visita é um plantão comum com um motivo (shifts.purpose): mesma convocação pela Dona Claudia, mesmo
check-in com localização, mesma fatura e mesmo repasse. Só muda o preço (por hora de companhia) e quem pode
atender. Sem banho, troca ou remédio: isso é plantão de cuidado.

Fase 1 vale só para famílias do Home Care (linha "care"). Acompanhante sem formação de cuidadora e
cliente só de companhia ficam para a fase 2.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from .audit import audit
from .http import ApiError
from .shifts import agency_tz, assign, cancel, candidates

# Motivo da visita: rótulo curto e ícone (common.js).
PURPOSES: dict[str, tuple[str, str]] = {
    "conversa": ("Conversa", "coffee"),
    "consulta": ("Consulta", "steth"),
    "mercado": ("Mercado", "cart"),
    "passeio": ("Passeio", "sun"),
    "celular": ("Celular", "phone"),
    "casa": ("Em casa", "home"),
}
# Frase usada na convocação: "Companhia: levar à consulta".
PURPOSE_TASK = {"conversa": "conversa e companhia", "consulta": "levar à consulta", "mercado": "ir ao mercado",
                "passeio": "passeio", "celular": "ajuda com celular", "casa": "ajuda leve em casa"}

DEFAULT_HOURLY_CENTS = 6500          # R$ 65/h para a família (Rodrigo, 20/12/2026; a coordenação muda por idoso)
DURATIONS = (60, 120, 180, 240)      # 1h a 4h
MIN_NOTICE = timedelta(hours=12)     # pedido com pelo menos 12h de antecedência
MAX_AHEAD = timedelta(days=30)
EARLIEST, LATEST_END = time(7, 0), time(21, 0)
MAX_OPEN = 4                         # pedidos futuros por idoso ao mesmo tempo
FAMILY_CANCEL_BEFORE = timedelta(hours=2)
LOW_RATING = 3


def hourly_cents(patient: dict) -> int:
    return patient.get("billing_companion_cents") or DEFAULT_HOURLY_CENTS


def label(purpose: str | None) -> str | None:
    return PURPOSES[purpose][0] if purpose in PURPOSES else None


def purposes() -> list[dict]:
    return [{"value": k, "label": v[0], "icon": v[1]} for k, v in PURPOSES.items()]


def window(day: date, start: time, minutes: int, tz) -> tuple[datetime, datetime]:
    """Início e fim da visita, validados (horário de dia, antecedência, até 30 dias)."""
    if minutes not in DURATIONS:
        raise ApiError(422, "duração de 1 a 4 horas")
    starts = datetime.combine(day, start, tzinfo=tz)
    ends = starts + timedelta(minutes=minutes)
    if start < EARLIEST or ends.date() != day or ends.time() > LATEST_END:
        raise ApiError(422, "companhia entre 07:00 e 21:00")
    now = datetime.now(tz)
    if starts - now < MIN_NOTICE:
        raise ApiError(422, "peça com pelo menos 12 horas de antecedência")
    if starts - now > MAX_AHEAD:
        raise ApiError(422, "dá para pedir até 30 dias à frente")
    return starts, ends


def request_visit(cur: Any, patient: dict, user: dict, day: date, start: time, minutes: int, purpose: str,
                  note: str | None) -> dict:
    """Cria a visita e já convida a cuidadora mais indicada (perto, livre, que faz companhia).
    Sem ninguém disponível, a visita fica aberta na agenda para a coordenação escalar."""
    if patient["service_line"] != "care":
        raise ApiError(422, "companhia por enquanto só para famílias do Home Care")
    if purpose not in PURPOSES:
        raise ApiError(422, "motivo inválido")
    tz = agency_tz(cur, patient["agency_id"])
    starts, ends = window(day, start, minutes, tz)
    cur.execute("SELECT count(*) AS n FROM shifts WHERE patient_id = %s AND purpose IS NOT NULL AND starts_at > now() "
                "AND status IN ('open', 'offered', 'confirmed')", (patient["id"],))
    if cur.fetchone()["n"] >= MAX_OPEN:
        raise ApiError(409, f"já há {MAX_OPEN} visitas de companhia marcadas; espere uma acontecer")
    cur.execute("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category, purpose, family_note, "
                "requested_by) VALUES (%s, %s, %s, %s, 'cuidador', %s, %s, %s) RETURNING *",
                (patient["agency_id"], patient["id"], starts, ends, purpose, note or None, user["id"]))
    shift = cur.fetchone()
    audit(cur, patient["agency_id"], user["id"], "companion:request", "shifts", shift["id"],
          after={"purpose": purpose, "starts_at": starts, "minutes": minutes})
    best = next((c for c in candidates(cur, shift) if c["eligible"]), None)
    if best:
        shift, _ = assign(cur, shift, best["caregiver_id"], user, confirmed=False, channel="app")
    return shift


def family_cancel(cur: Any, shift: dict, user: dict) -> dict:
    if shift["purpose"] is None:
        raise ApiError(409, "só visitas de companhia podem ser canceladas por aqui; fale com a coordenação")
    if shift["status"] not in ("open", "offered", "confirmed"):
        raise ApiError(409, "esta visita não pode mais ser cancelada")
    if shift["starts_at"] - datetime.now(shift["starts_at"].tzinfo) < FAMILY_CANCEL_BEFORE:
        raise ApiError(409, "faltam menos de 2 horas: fale com a coordenação")
    if shift["caregiver_id"] and shift["status"] == "confirmed":
        from .messages import enqueue
        cur.execute("SELECT phone FROM users WHERE id = %s", (shift["caregiver_id"],))
        row = cur.fetchone()
        tz = agency_tz(cur, shift["agency_id"])
        d = shift["starts_at"].astimezone(tz)
        if row and row["phone"]:
            enqueue(cur, phone=row["phone"], kind="text", agency_id=shift["agency_id"], user_id=shift["caregiver_id"],
                    params={"text": f"A família cancelou a visita de companhia de {d:%d/%m} às {d:%H:%M}. "
                                    "Obrigada por ter aceitado."},
                    dedupe_key=f"companion-cancel:{shift['id']}", shift_id=shift["id"])
    return cancel(cur, shift, user, "cancelada pela família")


def rate(cur: Any, shift: dict, user: dict, stars: int, note: str | None) -> dict:
    if shift["status"] not in ("completed", "approved", "paid"):
        raise ApiError(409, "dá para avaliar depois que a visita acontece")
    cur.execute("UPDATE shifts SET rating = %s, rating_note = %s, rated_at = now() WHERE id = %s RETURNING *",
                (stars, note or None, shift["id"]))
    after = cur.fetchone()
    audit(cur, shift["agency_id"], user["id"], "companion:low_rating" if stars <= LOW_RATING else "companion:rating",
          "shifts", shift["id"], after={"rating": stars, "note": note})
    return after
