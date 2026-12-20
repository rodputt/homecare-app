"""A família cuida da agenda do idoso (Home Care).

Pelo app, a família:
- vê a agenda das próximas duas semanas, com quem vai em cada plantão;
- muda a rotina da semana (dias, horários, duração e quem prefere), valendo a partir de 3 dias à frente;
- pede plantão extra com pelo menos 24 horas de antecedência;
- cancela um plantão com pelo menos 48 horas de antecedência.

A Dona Claudia convida sozinha quem está livre e perto (autofill) para o que a família marcou. A central só
entra no que é crítico: mudança em cima da hora, enfermagem (técnico ou enfermeiro), plantão que ninguém aceitou
perto do início (os alertas de buraco de jobs.gap_alerts) e idosos em que ela desligou a agenda da família.

Regras de trabalho: o profissional é CLT intermitente, então a mudança da rotina respeita os 3 dias de
antecedência da convocação (CLT art. 452-A, § 1º). Plantão extra com menos de 3 dias vai como convocação que a
pessoa aceita ou recusa (o aceite fica registrado), como já acontece com a coordenação.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from .audit import audit
from .http import ApiError
from .scheduling import fmt_hhmm
from .shifts import agency_tz, assign, cancel, candidates, local_midnight

FAMILY_CATEGORY = "cuidador"                 # a família marca cuidador; enfermagem fica com a central
EXTRA_DURATIONS = (120, 180, 240, 360, 480, 720)
EXTRA_NOTICE = timedelta(hours=24)
EXTRA_AHEAD = timedelta(days=30)
MAX_OPEN_EXTRAS = 6
CANCEL_NOTICE = timedelta(hours=48)
ROUTINE_NOTICE_DAYS = 3                      # CLT art. 452-A, § 1º
ROUTINE_MIN, ROUTINE_MAX = 120, 720          # 2h a 12h por plantão
MAX_ROUTINE_SLOTS = 21
AGENDA_DAYS = 14
# A Dona Claudia convida sozinha até 14 dias à frente; a menos de 6h do início, o buraco é da central.
AUTOFILL_AHEAD = timedelta(days=14)
AUTOFILL_STOP = timedelta(hours=6)
QUICK_REPLY = timedelta(hours=48)            # plantão perto: o convite vale 3h, depois vai para a próxima pessoa
QUICK_EXPIRY = timedelta(hours=3)
CRITICAL = timedelta(hours=24)

DONE = ("completed", "approved", "paid")


def enabled(patient: dict) -> bool:
    return (patient.get("service_line") or "care") == "care" and bool(patient.get("family_schedules", True))


def guard(patient: dict) -> None:
    if (patient.get("service_line") or "care") != "care":
        raise ApiError(422, "na limpeza, a agenda é feita pela central")
    if not patient.get("family_schedules", True):
        raise ApiError(409, "a agenda deste idoso está com a coordenação; fale com ela")


def _notify(cur: Any, shift: dict, text: str, key: str) -> None:
    if not shift.get("caregiver_id"):
        return
    from .messages import enqueue
    cur.execute("SELECT phone FROM users WHERE id = %s", (shift["caregiver_id"],))
    row = cur.fetchone()
    if row and row["phone"]:
        enqueue(cur, phone=row["phone"], kind="text", agency_id=shift["agency_id"], user_id=shift["caregiver_id"],
                params={"text": text}, dedupe_key=key, shift_id=shift["id"])


def _when(cur: Any, shift: dict) -> str:
    d = shift["starts_at"].astimezone(agency_tz(cur, shift["agency_id"]))
    return f"{d:%d/%m} às {d:%H:%M}"


# ------------------------------------------------------------------------------------------ ver

def agenda(cur: Any, patient: dict, now: datetime) -> list[dict]:
    """Plantões e visitas dos próximos 14 dias (inclui o que está acontecendo agora)."""
    from .companion import label
    from .profile import photo_url
    tz = agency_tz(cur, patient["agency_id"])
    end = local_midnight(now.astimezone(tz).date() + timedelta(days=AGENDA_DAYS), tz)
    cur.execute(
        "SELECT sh.*, u.name AS caregiver_name, c.photo_updated_at, r.role AS requested_role "
        "FROM shifts sh LEFT JOIN users u ON u.id = sh.caregiver_id LEFT JOIN caregivers c ON c.user_id = sh.caregiver_id "
        "LEFT JOIN users r ON r.id = sh.requested_by "
        "WHERE sh.patient_id = %s AND sh.status NOT IN ('cancelled', 'no_show') AND sh.ends_at > %s AND sh.starts_at < %s "
        "ORDER BY sh.starts_at, sh.id", (patient["id"], now, end))
    out = []
    for s in cur.fetchall():
        sure = s["status"] in ("confirmed", "in_progress", *DONE)
        left = s["starts_at"] - now
        out.append({
            "id": s["id"], "starts_at": s["starts_at"], "ends_at": s["ends_at"], "status": s["status"],
            "category": s["required_category"],
            "kind": "companhia" if s["purpose"] else "extra" if s["slot_id"] is None else "rotina",
            "purpose_label": label(s["purpose"]),
            "by_family": s["requested_role"] == "family",
            "note": s["family_note"],
            # Nome e foto só depois do aceite: convite pendente ainda pode mudar de pessoa.
            "caregiver": {"id": s["caregiver_id"], "name": s["caregiver_name"],
                          "photo_url": photo_url({"id": s["caregiver_id"], "photo_updated_at": s["photo_updated_at"]})}
            if sure and s["caregiver_id"] else None,
            # Ainda sem ninguém e começa em menos de 24h: a coordenação foi avisada e está cuidando.
            "central": s["status"] in ("open", "offered") and left < CRITICAL,
            "can_cancel": s["purpose"] is None and s["required_category"] == FAMILY_CATEGORY and s["status"] in ("open", "offered", "confirmed") and left >= CANCEL_NOTICE,
        })
    return out


def _plan_for_change(cur: Any, pid: int, first_day: date) -> dict | None:
    """O plano que vale no primeiro dia em que a família pode mudar (ou o próximo que começa depois)."""
    cur.execute("SELECT * FROM care_plans WHERE patient_id = %s AND (valid_to IS NULL OR valid_to >= %s) "
                "ORDER BY valid_from DESC LIMIT 1", (pid, first_day))
    return cur.fetchone()


def first_change_day(now: datetime) -> date:
    return now.date() + timedelta(days=ROUTINE_NOTICE_DAYS)


def routine(cur: Any, patient: dict, now: datetime) -> dict:
    first = first_change_day(now)
    plan = _plan_for_change(cur, patient["id"], first)
    slots = []
    if plan:
        cur.execute("SELECT s.*, u.name AS preferred_name FROM care_plan_slots s LEFT JOIN users u ON u.id = s.preferred_caregiver_id "
                    "WHERE s.care_plan_id = %s ORDER BY s.weekday, s.start_minute, s.id", (plan["id"],))
        slots = [{"weekday": s["weekday"], "start": fmt_hhmm(s["start_minute"]), "duration_minutes": s["duration_minutes"],
                  "category": s["required_category"], "headcount": s["headcount"],
                  "preferred": s["preferred_caregiver_id"] and {"id": s["preferred_caregiver_id"], "name": s["preferred_name"]},
                  # Enfermagem (técnico, enfermeiro) e plantão com duas pessoas: só a coordenação muda.
                  "locked": s["required_category"] != FAMILY_CATEGORY or s["headcount"] > 1}
                 for s in cur.fetchall()]
    return {"valid_from": plan and plan["valid_from"], "slots": slots, "first_change_day": first,
            "by_family": bool(plan and plan["created_by"] and _is_family(cur, plan["created_by"]))}


def _is_family(cur: Any, uid: int) -> bool:
    cur.execute("SELECT role FROM users WHERE id = %s", (uid,))
    row = cur.fetchone()
    return bool(row and row["role"] == "family")


def team_options(cur: Any, patient: dict, now: datetime) -> list[dict]:
    """Quem a família pode marcar como preferido: quem já cuidou ou está escalado (90 dias para trás e para frente)."""
    from .profile import photo_url
    cur.execute("SELECT DISTINCT u.id, u.name, c.category, c.photo_updated_at FROM shifts sh "
                "JOIN users u ON u.id = sh.caregiver_id JOIN caregivers c ON c.user_id = u.id "
                "WHERE sh.patient_id = %s AND sh.status NOT IN ('cancelled', 'no_show') AND c.active AND u.status <> 'disabled' "
                "AND c.category IN ('cuidador', 'tecnico_enfermagem') AND sh.starts_at BETWEEN %s AND %s ORDER BY u.name",
                (patient["id"], now - timedelta(days=90), now + timedelta(days=90)))
    return [{"id": r["id"], "name": r["name"], "category": r["category"],
             "photo_url": photo_url({"id": r["id"], "photo_updated_at": r["photo_updated_at"]})} for r in cur.fetchall()]


# ------------------------------------------------------------------------------------------ plantão extra

def request_extra(cur: Any, patient: dict, user: dict, day: date, start: time, minutes: int, note: str | None) -> dict:
    guard(patient)
    if minutes not in EXTRA_DURATIONS:
        raise ApiError(422, "duração de 2, 3, 4, 6, 8 ou 12 horas")
    tz = agency_tz(cur, patient["agency_id"])
    starts = datetime.combine(day, start, tzinfo=tz)
    ends = starts + timedelta(minutes=minutes)
    now = datetime.now(tz)
    if starts - now < EXTRA_NOTICE:
        raise ApiError(422, "plantão extra com pelo menos 24 horas de antecedência; antes disso, fale com a coordenação")
    if starts - now > EXTRA_AHEAD:
        raise ApiError(422, "dá para pedir até 30 dias à frente")
    cur.execute("SELECT count(*) AS n FROM shifts WHERE patient_id = %s AND slot_id IS NULL AND purpose IS NULL "
                "AND requested_by IS NOT NULL AND starts_at > now() AND status IN ('open', 'offered', 'confirmed')",
                (patient["id"],))
    if cur.fetchone()["n"] >= MAX_OPEN_EXTRAS:
        raise ApiError(409, f"já há {MAX_OPEN_EXTRAS} plantões extras marcados; para mais, mude a rotina da semana")
    cur.execute("SELECT 1 FROM shifts WHERE patient_id = %s AND status NOT IN ('cancelled', 'no_show') "
                "AND tstzrange(starts_at, ends_at) && tstzrange(%s, %s) AND purpose IS NULL LIMIT 1",
                (patient["id"], starts, ends))
    if cur.fetchone():
        raise ApiError(409, "já tem plantão nesse horário")
    cur.execute("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category, family_note, requested_by) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *",
                (patient["agency_id"], patient["id"], starts, ends, FAMILY_CATEGORY, note or None, user["id"]))
    shift = cur.fetchone()
    audit(cur, patient["agency_id"], user["id"], "family:extra", "shifts", shift["id"],
          after={"starts_at": starts, "minutes": minutes})
    return offer_next(cur, shift) or shift


# ------------------------------------------------------------------------------------------ cancelar

def family_cancel(cur: Any, shift: dict, patient: dict, user: dict) -> dict:
    guard(patient)
    if shift["purpose"] is not None:
        raise ApiError(409, "visita de companhia se cancela na tela da Companhia")
    if shift["required_category"] != FAMILY_CATEGORY:
        raise ApiError(409, "plantão de enfermagem: fale com a coordenação")
    if shift["status"] not in ("open", "offered", "confirmed"):
        raise ApiError(409, "este plantão não pode mais ser cancelado")
    if shift["starts_at"] - datetime.now(shift["starts_at"].tzinfo) < CANCEL_NOTICE:
        raise ApiError(409, "faltam menos de 48 horas: fale com a coordenação")
    if shift["status"] in ("offered", "confirmed"):
        _notify(cur, shift, f"A família cancelou o plantão com {patient['name']} de {_when(cur, shift)}. "
                            "Ele saiu da sua agenda.", f"family-cancel:{shift['id']}")
    audit(cur, shift["agency_id"], user["id"], "family:cancel", "shifts", shift["id"],
          before={"status": shift["status"], "caregiver_id": shift["caregiver_id"]})
    return cancel(cur, shift, user, "cancelado pela família")


# ------------------------------------------------------------------------------------------ rotina da semana

def save_routine(cur: Any, patient: dict, user: dict, slots: list[dict], valid_from: date | None) -> dict:
    """Troca os horários de cuidador da rotina; os travados (enfermagem, duas pessoas) continuam como estão.

    `slots`: weekday, start (minutos), duration_minutes, preferred_caregiver_id (opcional).
    Plantões já aceitos que continuam iguais na rotina nova ficam com a mesma pessoa. Os que saíram da rotina são
    cancelados e quem ia recebe aviso. Os horários novos recebem convite da Dona Claudia."""
    from .care_plan import create_version
    guard(patient)
    tz = agency_tz(cur, patient["agency_id"])
    now = datetime.now(tz)
    first = first_change_day(now)
    valid_from = valid_from or first
    if valid_from < first:
        raise ApiError(422, f"a rotina nova começa a valer em {first:%d/%m} ou depois (3 dias para avisar a equipe)")
    if valid_from > now.date() + timedelta(days=60):
        raise ApiError(422, "escolha uma data nos próximos 60 dias")
    if len(slots) > MAX_ROUTINE_SLOTS:
        raise ApiError(422, f"até {MAX_ROUTINE_SLOTS} plantões por semana")
    for s in slots:
        if not ROUTINE_MIN <= s["duration_minutes"] <= ROUTINE_MAX or s["duration_minutes"] % 30:
            raise ApiError(422, "cada plantão de 2 a 12 horas, em meias horas")
        if s["start"] % 30:
            raise ApiError(422, "horários em hora cheia ou meia hora")
    team = {t["id"] for t in team_options(cur, patient, now)}
    for s in slots:
        if s.get("preferred_caregiver_id") and s["preferred_caregiver_id"] not in team:
            raise ApiError(422, "a pessoa preferida precisa ser da equipe que já cuida")
    # Sobreposição entre os horários da família (o mesmo idoso não tem dois cuidadores ao mesmo tempo).
    week = sorted(((s["weekday"] - 1) * 1440 + s["start"], (s["weekday"] - 1) * 1440 + s["start"] + s["duration_minutes"])
                  for s in slots)
    for (a0, a1), (b0, _b1) in zip(week, week[1:]):
        if b0 < a1:
            raise ApiError(422, "dois plantões se sobrepõem na rotina")
    if week and week[-1][1] > 7 * 1440 and week[-1][1] - 7 * 1440 > week[0][0]:
        raise ApiError(422, "o plantão de domingo à noite encosta no de segunda")

    current = _plan_for_change(cur, patient["id"], valid_from)
    kept, tasks, notes = [], [], None
    if current:
        cur.execute("SELECT * FROM care_plan_slots WHERE care_plan_id = %s", (current["id"],))
        kept = [{"weekday": s["weekday"], "start": s["start_minute"], "duration_minutes": s["duration_minutes"],
                 "category": s["required_category"], "headcount": s["headcount"],
                 "preferred_caregiver_id": s["preferred_caregiver_id"]}
                for s in cur.fetchall() if s["required_category"] != FAMILY_CATEGORY or s["headcount"] > 1]
        cur.execute("SELECT title, suggested_minute AS suggested_time, required FROM care_tasks WHERE care_plan_id = %s "
                    "ORDER BY position, id", (current["id"],))
        tasks = cur.fetchall()
        notes = current["notes"]
        if current["valid_from"] >= valid_from:  # já há versão começando nesse dia (a família mudou de novo)
            raise ApiError(409, f"já há uma mudança marcada para {current['valid_from']:%d/%m}; escolha um dia depois dela")
    new_slots = kept + [{**s, "category": FAMILY_CATEGORY, "headcount": 1} for s in slots]
    if not new_slots:
        raise ApiError(422, "a rotina precisa de pelo menos um plantão; para pausar o cuidado, fale com a coordenação")

    plan, review, _created = create_version(cur, patient["agency_id"], patient["id"], user["id"], valid_from=valid_from,
                                            valid_to=None, notes=notes, slots=new_slots, tasks=tasks, tz=tz,
                                            today=now.date(), action="family:routine")
    # Plantões do plano antigo que já tinham alguém: se o horário continua igual, fica com a mesma pessoa.
    cur.execute("SELECT id, weekday, start_minute, duration_minutes, required_category FROM care_plan_slots "
                "WHERE care_plan_id = %s", (plan["id"],))
    by_shape = {(s["weekday"], s["start_minute"], s["duration_minutes"], s["required_category"]): s["id"]
                for s in cur.fetchall()}
    kept_n = cancelled_n = 0
    for sh in review:
        local = sh["starts_at"].astimezone(tz)
        shape = (local.isoweekday(), local.hour * 60 + local.minute,
                 int((sh["ends_at"] - sh["starts_at"]).total_seconds() // 60), sh["required_category"])
        new_slot = by_shape.get(shape)
        if new_slot:
            # Tira o gêmeo vazio que generate_shifts acabou de criar para o mesmo horário e herda o slot.
            cur.execute("DELETE FROM shifts WHERE slot_id = %s AND starts_at = %s AND seq = %s AND status = 'open'",
                        (new_slot, sh["starts_at"], sh["seq"]))
            cur.execute("UPDATE shifts SET slot_id = %s WHERE id = %s", (new_slot, sh["id"]))
            kept_n += 1
        else:
            _notify(cur, sh, f"A família mudou a rotina de {patient['name']}: o plantão de {_when(cur, sh)} saiu da agenda.",
                    f"family-routine:{sh['id']}")
            cancel(cur, sh, user, "rotina alterada pela família")
            cancelled_n += 1
    offered = autofill(cur, patient["agency_id"], now, patient_id=patient["id"])
    return {"valid_from": valid_from, "kept": kept_n, "cancelled": cancelled_n, "offered": offered}


# ------------------------------------------------------------------------------------------ Dona Claudia escala

def offer_next(cur: Any, shift: dict) -> dict | None:
    """Convida a melhor pessoa elegível que ainda não foi convidada para este plantão."""
    cur.execute("SELECT DISTINCT caregiver_id FROM shift_offers WHERE shift_id = %s", (shift["id"],))
    tried = {r["caregiver_id"] for r in cur.fetchall()}
    best = next((c for c in candidates(cur, shift) if c["eligible"] and c["caregiver_id"] not in tried), None)
    if best is None:
        return None
    new, _ = assign(cur, shift, best["caregiver_id"], {"id": None, "role": "system"}, confirmed=False, channel="app")
    now = datetime.now(shift["starts_at"].tzinfo)
    if shift["starts_at"] - now < QUICK_REPLY:
        cur.execute("UPDATE shift_offers SET expires_at = %s WHERE shift_id = %s AND response = 'pending'",
                    (now + QUICK_EXPIRY, shift["id"]))
    return new


def autofill(cur: Any, agency_id: int, now: datetime, *, patient_id: int | None = None) -> int:
    """Convida alguém para os plantões de cuidador abertos que a família marcou (extra ou rotina feita por ela), de 6h
    a 14 dias à frente (enfermagem continua com a central, mesmo na rotina que a família salvou). Quem recusou ou deixou vencer não é chamado de novo; sem ninguém, o plantão fica para a central."""
    sql = ("SELECT sh.* FROM shifts sh JOIN patients p ON p.id = sh.patient_id "
           "LEFT JOIN care_plan_slots s ON s.id = sh.slot_id LEFT JOIN care_plans cp ON cp.id = s.care_plan_id "
           "LEFT JOIN users pu ON pu.id = cp.created_by LEFT JOIN users ru ON ru.id = sh.requested_by "
           "WHERE sh.agency_id = %s AND sh.status = 'open' AND sh.required_category = 'cuidador' AND p.family_schedules AND p.service_line = 'care' "
           "AND p.status = 'active' AND sh.starts_at > %s AND sh.starts_at < %s "
           "AND (ru.role = 'family' OR pu.role = 'family')")
    params: list[Any] = [agency_id, now + AUTOFILL_STOP, now + AUTOFILL_AHEAD]
    if patient_id is not None:
        sql += " AND sh.patient_id = %s"
        params.append(patient_id)
    cur.execute(sql + " ORDER BY sh.starts_at FOR UPDATE OF sh SKIP LOCKED", params)
    n = 0
    for sh in cur.fetchall():
        if offer_next(cur, sh):
            n += 1
    return n


# ------------------------------------------------------------------------------------------ para a central

def activity(cur: Any, agency_id: int, since: datetime) -> list[dict]:
    """O que as famílias mexeram na agenda (para a central acompanhar sem precisar agir)."""
    cur.execute(
        "SELECT a.action, a.at, a.entity, a.entity_id, a.after, u.name AS who, "
        "coalesce(p1.name, p2.name) AS patient_name, coalesce(p1.id, p2.id) AS patient_id "
        "FROM audit_log a JOIN users u ON u.id = a.actor_id "
        "LEFT JOIN shifts sh ON a.entity = 'shifts' AND sh.id = a.entity_id LEFT JOIN patients p1 ON p1.id = sh.patient_id "
        "LEFT JOIN care_plans cp ON a.entity = 'care_plans' AND cp.id = a.entity_id LEFT JOIN patients p2 ON p2.id = cp.patient_id "
        "WHERE a.agency_id = %s AND a.action IN ('family:extra', 'family:cancel', 'family:routine') AND a.at >= %s "
        "ORDER BY a.at DESC LIMIT 50", (agency_id, since))
    out = []
    for r in cur.fetchall():
        what = {"family:extra": "pediu plantão extra", "family:cancel": "cancelou um plantão",
                "family:routine": "mudou a rotina da semana"}[r["action"]]
        out.append({"at": r["at"], "who": r["who"], "patient_id": r["patient_id"], "patient_name": r["patient_name"],
                    "action": r["action"], "text": what})
    return out
