"""Portal da família (Eça Família): quem contrata quer saber se tem alguém lá e como foi o dia.

A família vê só os idosos de quem é contato (patient_contacts.user_id), só o nome de quem cuida
e a linha do tempo do dia em linguagem de casa, e as faturas a pagar. Nada de telefone,
valor de salário ou dados de outros idosos."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from flask import Response, jsonify, request

from heroku_app import get_db

from .. import billing
from ..audit import audit
from ..auth import STAFF, current, require_role
from ..http import ApiError, Fields, body, not_found, to_json
from ..lines import guard_line
from .. import elder as E
from ..profile import photo_url
from ..shifts import agency_tz, local_midnight
from . import api

DONE = ("completed", "approved", "paid")


def _patients(cur, user_id: int) -> list[dict]:
    cur.execute("SELECT p.id, p.name, p.agency_id, p.service_line, p.care_level, p.photo_updated_at, p.profile_done_at, "
                "pc.relation FROM patient_contacts pc JOIN patients p ON p.id = pc.patient_id "
                "WHERE pc.user_id = %s AND p.status <> 'discharged' ORDER BY p.name", (user_id,))
    return cur.fetchall()


def _day(cur, patient: dict, tz, now: datetime) -> dict:
    today = now.astimezone(tz).date()
    start, end = local_midnight(today, tz), local_midnight(today + timedelta(days=1), tz)
    cur.execute(
        "SELECT sh.id, sh.starts_at, sh.ends_at, sh.status, sh.purpose, u.name AS caregiver_name, a.check_in_at, a.check_out_at "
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
            events.append({"at": s["check_out_at"], "kind": "saida",
                           "text": f"{s['caregiver_name']} encerrou {'a visita de companhia' if s['purpose'] else 'o plantão'}"})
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
        out = [{"id": p["id"], "name": p["name"], "relation": p["relation"], "line": p["service_line"],
                "care_level": p["care_level"], "photo_url": E.photo_url(p), "profile_done": p["profile_done_at"] is not None,
                "day": _day(cur, p, tz, now), "week": _week(cur, p, tz, now)} for p in pats]
    # A entrevista abre sozinha enquanto o perfil do idoso não estiver pronto (nunca na conta da revisão das lojas).
    from ..nativo import review_email
    ask = next((p["id"] for p in pats if p["profile_done_at"] is None), None)
    if (me_.get("email") or "").lower() == review_email():
        ask = None
    return jsonify(to_json({"name": me_["name"], "patients": out, "ask_profile": ask, "generated_at": now}))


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


# ------------------------------------------------------------------------------ perfil do idoso (entrevista)

PATIENT_SELECT = ("SELECT p.id, p.agency_id, p.name, p.service_line, p.care_level, p.about, p.profile, p.profile_done_at, "
                  "p.photo_updated_at FROM patients p ")


def _mine(cur, pid: int) -> dict:
    """O idoso, se a família logada é contato dele; senão 404 (não conta que ele existe)."""
    cur.execute(PATIENT_SELECT + "JOIN patient_contacts pc ON pc.patient_id = p.id "
                "WHERE p.id = %s AND pc.user_id = %s AND p.status <> 'discharged'", (pid, current()["id"]))
    row = cur.fetchone()
    if row is None:
        raise not_found("idoso")
    return row


def visible_patient(cur, pid: int) -> dict:
    """Quem vê o perfil do idoso: a equipe da agência, a família dele e quem tem plantão com ele."""
    me_ = current()
    cur.execute(PATIENT_SELECT + "WHERE p.id = %s AND p.agency_id = %s", (pid, me_["agency_id"]))
    row = cur.fetchone()
    if row is None:
        raise not_found("idoso")
    if me_["role"] in STAFF:
        guard_line(row["service_line"], "idoso")
        return row
    if me_["role"] == "family":
        cur.execute("SELECT 1 FROM patient_contacts WHERE patient_id = %s AND user_id = %s", (pid, me_["id"]))
    elif me_["role"] == "caregiver":  # tem plantão com ele, ou foi convidado para um
        cur.execute("SELECT 1 FROM shifts WHERE patient_id = %s AND caregiver_id = %s AND status <> 'cancelled' "
                    "UNION ALL SELECT 1 FROM shift_offers o JOIN shifts sh ON sh.id = o.shift_id "
                    "WHERE sh.patient_id = %s AND o.caregiver_id = %s AND o.response = 'pending' LIMIT 1",
                    (pid, me_["id"], pid, me_["id"]))
    else:
        raise not_found("idoso")
    if cur.fetchone() is None:
        raise not_found("idoso")
    return row


def _profile_payload(row: dict) -> dict:
    line = row["service_line"] or "care"
    answers = row["profile"] or {}
    return {"patient_id": row["id"], "name": row["name"], "line": line,
            "questions": E.questions_for(line, row["name"]), "answers": answers, "about": row["about"],
            "suggested_about": E.suggest_about(row["name"], line, answers), "photo_url": E.photo_url(row),
            "done": row["profile_done_at"] is not None, "card": E.card(row)}


@api.get("/family/patients/<int:pid>/profile")
@require_role("family")
def family_patient_profile(pid: int):
    with get_db().connection() as conn, conn.cursor() as cur:
        return jsonify(to_json(_profile_payload(_mine(cur, pid))))


@api.put("/family/patients/<int:pid>/profile")
@require_role("family")
def save_family_patient_profile(pid: int):
    """Salva a entrevista aos poucos: {"answers": {...}} junta com o que já havia (null apaga), "about" troca
    o texto livre e "done": true marca o perfil como pronto."""
    data = body()
    f = Fields(data)
    f.text("about", max_len=E.BY_ID["sobre"]["max_len"])
    f.boolean("done")
    f.check()
    from psycopg.types.json import Jsonb
    with get_db().connection() as conn, conn.cursor() as cur:
        row = _mine(cur, pid)
        answers = dict(row["profile"] or {})
        if "answers" in data:
            for k, v in E.clean_answers(data["answers"], row["service_line"] or "care").items():
                if v in (None, []):
                    answers.pop(k, None)
                else:
                    answers[k] = v
        sets, args = ["profile = %s", "profile_by = %s", "updated_at = now()"], [Jsonb(answers), current()["id"]]
        if "about" in data:
            sets.append("about = %s")
            args.append(f.out.get("about"))
        if f.out.get("done"):
            sets.append("profile_done_at = COALESCE(profile_done_at, now())")
        cur.execute(f"UPDATE patients SET {', '.join(sets)} WHERE id = %s", [*args, pid])
        return jsonify(to_json(_profile_payload(_mine(cur, pid))))


@api.post("/family/patients/<int:pid>/photo")
@require_role("family")
def save_family_patient_photo(pid: int):
    from .. import profile as P
    request.max_content_length = E.PHOTO_MAX_BYTES
    upload = request.files.get("photo")
    if upload is None:
        raise ApiError(422, "envie a foto no campo photo")
    data = upload.read(E.PHOTO_MAX_BYTES + 1)
    if len(data) > E.PHOTO_MAX_BYTES:
        raise ApiError(413, "foto grande demais (máximo 10 MB)")
    jpeg = P.process_photo(data)
    with get_db().connection() as conn, conn.cursor() as cur:
        _mine(cur, pid)
        cur.execute("UPDATE patients SET photo = %s, photo_updated_at = now() WHERE id = %s", (jpeg, pid))
        return jsonify(to_json(_profile_payload(_mine(cur, pid)))), 201


@api.delete("/family/patients/<int:pid>/photo")
@require_role("family")
def delete_family_patient_photo(pid: int):
    with get_db().connection() as conn, conn.cursor() as cur:
        _mine(cur, pid)
        cur.execute("UPDATE patients SET photo = NULL, photo_updated_at = NULL WHERE id = %s", (pid,))
        return jsonify(to_json(_profile_payload(_mine(cur, pid))))


@api.get("/patients/<int:pid>/profile")
@require_role(*STAFF, "caregiver", "family")
def patient_profile_card(pid: int):
    with get_db().connection() as conn, conn.cursor() as cur:
        return jsonify(to_json(E.card(visible_patient(cur, pid))))


@api.get("/patients/<int:pid>/photo")
@require_role(*STAFF, "caregiver", "family")
def patient_photo(pid: int):
    with get_db().connection() as conn, conn.cursor() as cur:
        visible_patient(cur, pid)
        cur.execute("SELECT photo FROM patients WHERE id = %s", (pid,))
        photo = cur.fetchone()["photo"]
    if not photo:
        raise not_found("foto")
    return Response(bytes(photo), mimetype="image/jpeg",
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


# ------------------------------------------------------------------------------ quem cuida

@api.get("/family/patients/<int:pid>/team")
@require_role("family")
def family_team(pid: int):
    """Quem cuidou nos últimos 30 dias ou vai cuidar nos próximos 30: foto, próxima vez, quantas vezes,
    e o que combina com o perfil do idoso. Sem telefone e sem valor de hora."""
    with get_db().connection() as conn, conn.cursor() as cur:
        pat = _mine(cur, pid)
        now = datetime.now(agency_tz(cur, pat["agency_id"]))
        cur.execute(
            "SELECT u.id, u.name, c.category, c.profile, c.bio, c.photo_updated_at, c.profile_done_at, "
            "count(*) FILTER (WHERE sh.status IN ('completed', 'approved', 'paid', 'in_progress')) AS done, "
            "max(sh.starts_at) FILTER (WHERE sh.starts_at <= %s AND sh.status IN ('completed', 'approved', 'paid', 'in_progress')) AS last_at, "
            "min(sh.starts_at) FILTER (WHERE sh.starts_at > %s AND sh.status = 'confirmed') AS next_at, "
            "bool_or(sh.status = 'in_progress') AS here "
            "FROM shifts sh JOIN users u ON u.id = sh.caregiver_id JOIN caregivers c ON c.user_id = u.id "
            "WHERE sh.patient_id = %s AND sh.status NOT IN ('cancelled', 'no_show') "
            "AND sh.starts_at BETWEEN %s AND %s GROUP BY u.id, c.user_id ORDER BY bool_or(sh.status = 'in_progress') DESC, "
            "min(sh.starts_at) FILTER (WHERE sh.starts_at > %s) NULLS LAST, u.name",
            (now, now, pid, now - timedelta(days=30), now + timedelta(days=30), now))
        rows = cur.fetchall()
    line = pat["service_line"] or "care"
    team = [{"id": r["id"], "name": r["name"], "category": r["category"],
             "photo_url": photo_url({"id": r["id"], "photo_updated_at": r["photo_updated_at"]}),
             "has_profile": r["profile_done_at"] is not None, "done": r["done"], "last_at": r["last_at"],
             "next_at": r["next_at"], "here": bool(r["here"]),
             "matches": E.matches(pat["profile"], r["profile"], line)} for r in rows]
    return jsonify(to_json({"patient": {"id": pat["id"], "name": pat["name"], "line": line,
                                        "profile_done": pat["profile_done_at"] is not None}, "team": team}))


# ------------------------------------------------------------------------------ pagamentos

def _mask(doc: str | None) -> str | None:
    d = billing.digits(doc)
    if len(d) == 11:
        return f"•••.{d[3:6]}.{d[6:9]}-••"
    if len(d) == 14:
        return f"{d[:2]}.{d[2:5]}.{d[5:8]}/••••-••"
    return None


@api.get("/family/billing")
@require_role("family")
def family_billing():
    """A área de pagamento da família: o que está em aberto, quanto já foi usado no mês (a próxima fatura),
    como a cobrança funciona e quem é o responsável pelo pagamento."""
    me_ = current()
    out = []
    with get_db().connection() as conn, conn.cursor() as cur:
        pats = _patients(cur, me_["id"])
        tz = agency_tz(cur, me_["agency_id"])
        today = datetime.now(tz).date()
        month_start = today.replace(day=1)
        for p in pats:
            cur.execute("SELECT id, name, billing_hourly_cents, billing_visit_cents, billing_companion_cents, service_line "
                        "FROM patients WHERE id = %s",
                        (p["id"],))
            pr_row = cur.fetchone()
            shifts = billing._billable(cur, me_["agency_id"], month_start, today, p["id"])
            pr = billing.price(pr_row, shifts)
            payer = billing._payer(cur, p["id"])
            cur.execute("SELECT count(*) FILTER (WHERE status IN ('pending', 'overdue')) AS open_n, "
                        "coalesce(sum(amount_cents) FILTER (WHERE status IN ('pending', 'overdue')), 0) AS open_cents, "
                        "coalesce(sum(amount_cents) FILTER (WHERE status = 'paid' AND paid_at >= %s), 0) AS paid_year "
                        "FROM invoices WHERE patient_id = %s", (date(today.year, 1, 1), p["id"]))
            tot = cur.fetchone()
            out.append({
                "patient_id": p["id"], "patient_name": p["name"], "line": pr_row["service_line"],
                "hourly_cents": pr_row["billing_hourly_cents"], "visit_cents": pr_row["billing_visit_cents"],
                "open_count": tot["open_n"], "open_cents": tot["open_cents"], "paid_year_cents": tot["paid_year"],
                "month": {"from": month_start, "to": today, "shifts": len(shifts), "minutes": pr["minutes"],
                          "amount_cents": pr["amount_cents"]},
                "payer": payer and {"name": payer["name"], "doc": _mask(payer["cpf_cnpj"]), "email": payer["email"],
                                    "is_me": payer["user_id"] == me_["id"], "ready": billing.payer_problem(payer) is None},
            })
    return jsonify(to_json({"patients": out}))


@api.get("/family/invoices/<int:iid>")
@require_role("family")
def family_invoice(iid: int):
    """Uma fatura com os plantões que entraram nela (dia, quem cuidou, horas e valor)."""
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        ids = [p["id"] for p in _patients(cur, me_["id"])]
        cur.execute("SELECT i.id, i.patient_id, p.name AS patient_name, i.starts_on, i.ends_on, i.minutes, i.hourly_cents, "
                    "i.amount_cents, i.due_date, i.status, i.invoice_url, i.pix_payload, i.paid_at, i.billing_type, "
                    "p.billing_visit_cents FROM invoices i JOIN patients p ON p.id = i.patient_id "
                    "WHERE i.id = %s AND i.patient_id = ANY(%s) AND i.status IN ('pending', 'overdue', 'paid', 'refunded')",
                    (iid, ids))
        inv = cur.fetchone()
        if inv is None:
            raise not_found("fatura")
        cur.execute("SELECT s.starts_at, ii.minutes, ii.amount_cents, split_part(u.name, ' ', 1) AS caregiver, s.purpose "
                    "FROM invoice_items ii JOIN shifts s ON s.id = ii.shift_id LEFT JOIN users u ON u.id = s.caregiver_id "
                    "WHERE ii.invoice_id = %s AND ii.active ORDER BY s.starts_at", (iid,))
        inv["items"] = cur.fetchall()
    return jsonify(to_json(inv))


@api.put("/family/patients/<int:pid>/payer")
@require_role("family")
def family_update_payer(pid: int):
    """Quem paga atualiza o próprio e-mail e CPF/CNPJ (é para onde vão a fatura e o recibo)."""
    f = Fields(body())
    f.email("email")
    f.text("cpf_cnpj", max_len=18)
    if f.out.get("cpf_cnpj"):
        if not billing.valid_cpf_cnpj(f.out["cpf_cnpj"]):
            f.errors["cpf_cnpj"] = "CPF ou CNPJ inválido"
        else:
            f.out["cpf_cnpj"] = billing.digits(f.out["cpf_cnpj"])
    f.check()
    if not f.out:
        raise ApiError(422, "nada para alterar")
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        _mine(cur, pid)
        cur.execute("SELECT * FROM patient_contacts WHERE patient_id = %s AND is_payer AND user_id = %s", (pid, me_["id"]))
        before = cur.fetchone()
        if before is None:
            raise ApiError(403, "só quem paga as faturas muda esses dados; fale com a coordenação")
        out = dict(f.out)
        if "cpf_cnpj" in out and out["cpf_cnpj"] != before["cpf_cnpj"]:
            out["asaas_customer_id"] = None  # documento novo: o cliente no Asaas precisa ser outro
        cur.execute(f"UPDATE patient_contacts SET {', '.join(k + ' = %s' for k in out)} WHERE id = %s",
                    [*out.values(), before["id"]])
        audit(cur, me_["agency_id"], me_["id"], "update", "patient_contacts", before["id"],
              after={k: ("***" if k == "cpf_cnpj" else v) for k, v in out.items()})
    return family_billing()


# ------------------------------------------------------------------------------ as telas de perfil

@api.get("/my/patients/<int:pid>")
@require_role("caregiver")
def my_patient(pid: int):
    """Tela de perfil do idoso (ou da casa) no app do profissional: o perfil contado pela família, o nível de
    cuidado, a rotina do plano e a relação com quem pergunta (próximo plantão, quantas vezes já foi). Endereço
    só para quem tem plantão confirmado. Nada de telefone, CPF ou valores."""
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        row = visible_patient(cur, pid)
        now = datetime.now(agency_tz(cur, row["agency_id"]))
        cur.execute("SELECT care_level, address FROM patients WHERE id = %s", (pid,))
        extra = cur.fetchone()
        cur.execute("SELECT count(*) FILTER (WHERE status IN ('completed', 'approved', 'paid')) AS done, "
                    "min(starts_at) FILTER (WHERE starts_at > %s AND status IN ('confirmed', 'in_progress')) AS next_at, "
                    "bool_or(status IN ('confirmed', 'in_progress')) AS booked "
                    "FROM shifts WHERE patient_id = %s AND caregiver_id = %s", (now, pid, me_["id"]))
        rel = cur.fetchone()
        cur.execute("SELECT t.title, t.suggested_minute, t.required FROM care_tasks t JOIN care_plans cp ON cp.id = t.care_plan_id "
                    "WHERE cp.patient_id = %s AND cp.valid_from <= %s AND (cp.valid_to IS NULL OR cp.valid_to >= %s) "
                    "ORDER BY cp.valid_from DESC, t.position, t.id", (pid, now.date(), now.date()))
        tasks = [{"title": t["title"], "required": t["required"],
                  "time": None if t["suggested_minute"] is None else f"{t['suggested_minute'] // 60:02d}:{t['suggested_minute'] % 60:02d}"}
                 for t in cur.fetchall()]
    return jsonify(to_json({"card": E.card(row), "care_level": extra["care_level"],
                            "address": extra["address"] if rel["booked"] else None,
                            "done_with_me": rel["done"], "next_with_me": rel["next_at"], "tasks": tasks}))


@api.get("/family/caregivers/<int:cid>")
@require_role("family")
def family_caregiver(cid: int):
    """Tela de perfil do profissional no app da família: o cartão da entrevista dele e, para cada idoso da
    família que ele atende, o que combina, o próximo plantão e quantas vezes já foi."""
    from ..profile import card as caregiver_card
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT u.id, u.name, c.category, c.bio, c.profile, c.profile_done_at, c.photo_updated_at "
                    "FROM caregivers c JOIN users u ON u.id = c.user_id WHERE c.user_id = %s AND c.agency_id = %s",
                    (cid, me_["agency_id"]))
        cg = cur.fetchone()
        pats = {p["id"]: p for p in _patients(cur, me_["id"])}
        if cg is None or not pats:
            raise not_found("profissional")
        tz = agency_tz(cur, me_["agency_id"])
        now = datetime.now(tz)
        cur.execute("SELECT p.id, p.name, p.service_line, p.profile, "
                    "count(*) FILTER (WHERE sh.status IN ('completed', 'approved', 'paid')) AS done, "
                    "min(sh.starts_at) FILTER (WHERE sh.starts_at > %s AND sh.status = 'confirmed') AS next_at, "
                    "bool_or(sh.status = 'in_progress') AS here "
                    "FROM shifts sh JOIN patients p ON p.id = sh.patient_id "
                    "WHERE sh.caregiver_id = %s AND sh.patient_id = ANY(%s) AND sh.status NOT IN ('cancelled', 'no_show') "
                    "GROUP BY p.id ORDER BY p.name", (now, cid, list(pats)))
        rows = cur.fetchall()
    if not rows:  # só quem atende ou vai atender um idoso da família
        raise not_found("profissional")
    return jsonify(to_json({
        "card": caregiver_card(cg),
        "with": [{"patient_id": r["id"], "patient_name": r["name"], "done": r["done"], "next_at": r["next_at"],
                  "here": bool(r["here"]), "matches": E.matches(r["profile"], cg["profile"], r["service_line"] or "care")}
                 for r in rows]}))
