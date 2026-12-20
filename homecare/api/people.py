"""Pessoas: conta atual, equipe (admin e coordenador), cuidadores e idosos."""
from __future__ import annotations

from typing import Any

import psycopg
from flask import jsonify

from heroku_app import get_db

from .. import geo
from .. import profile as profiles
from ..audit import audit
from ..auth import STAFF, current, require_role
from ..http import ApiError, Fields, body, not_found, to_json
from ..lines import cats_for, guard_category, guard_line, line_of_category, staff_line, view_line
from ..scheduling import LINES, fmt_hhmm
from . import api

EMPLOYMENT = ("clt_intermitente", "clt", "autonomo")


@api.get("/me")
@require_role()
def me():
    return jsonify(current())


# --------------------------------------------------------------------------- equipe

@api.get("/staff")
@require_role("admin")
def list_staff():
    rows = get_db().query(
        "SELECT id, role, name, email, phone, status, service_line, created_at FROM users "
        "WHERE agency_id = %s AND role IN ('admin', 'coordinator') "
        "AND (%s::text IS NULL OR service_line IS NULL OR service_line = %s) ORDER BY name",
        (current()["agency_id"], staff_line(), staff_line()))
    return jsonify(to_json(rows))


@api.post("/staff")
@require_role("admin")
def create_staff():
    """Cadastra admin ou coordenador pelo e-mail. O primeiro login Google com esse e-mail ativa a conta."""
    f = Fields(body())
    f.text("name", required=True, max_len=120)
    f.email("email", required=True)
    f.phone("phone")
    f.choice("role", ("admin", "coordinator"), required=True)
    f.choice("service_line", LINES)  # central de cuidado ou de limpeza; vazio = as duas
    f.check()
    me_ = current()
    # Quem é de uma central só cadastra gente da própria central.
    line = staff_line() or f.out.get("service_line")
    with get_db().connection() as conn, conn.cursor() as cur:
        try:
            cur.execute("INSERT INTO users (agency_id, role, name, email, phone, service_line) "
                        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, role, name, email, phone, status, service_line",
                        (me_["agency_id"], f.out["role"], f.out["name"], f.out["email"], f.out.get("phone"), line))
        except psycopg.errors.UniqueViolation:
            raise ApiError(409, "já existe uma conta com esse e-mail ou telefone") from None
        user = cur.fetchone()
        audit(cur, me_["agency_id"], me_["id"], "create", "users", user["id"], after=user)
    return jsonify(user), 201


# --------------------------------------------------------------------------- cuidadores

CAREGIVER_SELECT = (
    "SELECT u.id, u.name, u.email, u.phone, u.status, c.employment_type, c.category, c.cpf, c.coren, "
    "c.hourly_rate_cents, c.address, c.lat, c.lng, c.max_weekly_minutes, c.max_daily_minutes, "
    "c.min_rest_minutes, c.skills, c.active, c.pix_key, c.pix_key_type, c.geo_source, c.share_location, "
    "c.last_lat, c.last_lng, c.last_accuracy_m, c.last_seen_at, c.last_source, "
    "c.bio, c.profile, c.profile_done_at, c.photo_updated_at, c.does_companion FROM caregivers c JOIN users u ON u.id = c.user_id "
)


def _caregiver_fields(f: Fields, *, creating: bool) -> None:
    f.choice("employment_type", EMPLOYMENT)
    f.category("category", required=creating)
    f.text("cpf", max_len=14)
    f.text("coren", max_len=30)
    f.integer("hourly_rate_cents", lo=0, hi=100_000_00)
    f.text("address", max_len=300)
    f.number("lat", lo=-90, hi=90)
    f.number("lng", lo=-180, hi=180)
    f.integer("max_weekly_minutes", lo=0, hi=10080)
    f.integer("max_daily_minutes", lo=0, hi=1440)
    f.integer("min_rest_minutes", lo=0, hi=1440)
    f.boolean("active")
    f.boolean("does_companion")
    # Chave Pix para o repasse: só o admin altera, e a mudança vai para a auditoria.
    f.choice("pix_key_type", ("CPF", "CNPJ", "EMAIL", "PHONE", "EVP"))
    f.text("pix_key", max_len=140)
    if ("pix_key" in f.data or "pix_key_type" in f.data) and not f.errors.get("pix_key_type"):
        if (f.data.get("pix_key") in (None, "")) != (f.data.get("pix_key_type") in (None, "")):
            f.errors["pix_key"] = "informe pix_key e pix_key_type juntos (ou os dois vazios)"
        elif f.data.get("pix_key_type") is None and "pix_key_type" in f.data:
            f.out["pix_key_type"] = None
    skills = f.data.get("skills")
    if skills is not None:
        if not isinstance(skills, list) or not all(isinstance(s, str) and len(s) <= 60 for s in skills):
            f.errors["skills"] = "lista de textos"
        else:
            f.out["skills"] = [s.strip() for s in skills if s.strip()]


def _get_caregiver(cur: Any, agency_id: int, cid: int) -> dict:
    cur.execute(CAREGIVER_SELECT + "WHERE c.agency_id = %s AND c.user_id = %s", (agency_id, cid))
    row = cur.fetchone()
    if row is None:
        raise not_found("cuidador")
    guard_category(row["category"], "profissional")
    cur.execute("SELECT weekday, start_minute, end_minute FROM caregiver_availability WHERE caregiver_id = %s "
                "ORDER BY weekday, start_minute", (cid,))
    row["availability"] = [{"weekday": r["weekday"], "start": fmt_hhmm(r["start_minute"]),
                            "end": fmt_hhmm(r["end_minute"])} for r in cur.fetchall()]
    return _with_profile(row)


def _with_profile(row: dict) -> dict:
    """Foto e cartão do perfil (entrevista) junto com o cadastro."""
    row["photo_url"] = profiles.photo_url(row)
    row["profile_card"] = profiles.card(row)
    return row


@api.get("/caregivers")
@require_role(*STAFF)
def list_caregivers():
    rows = get_db().query(CAREGIVER_SELECT + "WHERE c.agency_id = %s AND c.category = ANY(%s) ORDER BY u.name",
                          (current()["agency_id"], cats_for(view_line())))
    return jsonify(to_json([_with_profile(r) for r in rows]))


@api.post("/caregivers")
@require_role("admin")
def create_caregiver():
    f = Fields(body())
    f.text("name", required=True, max_len=120)
    f.phone("phone", required=True)
    f.email("email")
    _caregiver_fields(f, creating=True)
    if staff_line() and f.out.get("category") and line_of_category(f.out["category"]) != staff_line():
        f.errors["category"] = "esta central só cadastra " + ("diaristas" if staff_line() == "cleaning" else "cuidado e enfermagem")
    if f.out.get("category") in ("tecnico_enfermagem", "enfermeiro") and not f.out.get("coren"):
        f.errors["coren"] = "obrigatório para técnico de enfermagem e enfermeiro"
    f.check()
    warning = geo.apply_address(f.out)
    me_ = current()
    cols = [k for k in f.out if k not in ("name", "phone", "email")]
    with get_db().connection() as conn, conn.cursor() as cur:
        try:
            cur.execute("INSERT INTO users (agency_id, role, name, phone, email) VALUES (%s, 'caregiver', %s, %s, %s) "
                        "RETURNING id", (me_["agency_id"], f.out["name"], f.out["phone"], f.out.get("email")))
        except psycopg.errors.UniqueViolation:
            raise ApiError(409, "já existe uma conta com esse telefone ou e-mail") from None
        uid = cur.fetchone()["id"]
        cur.execute(
            f"INSERT INTO caregivers (user_id, agency_id{''.join(', ' + c for c in cols)}) "
            f"VALUES (%s, %s{', %s' * len(cols)})", [uid, me_["agency_id"], *[f.out[c] for c in cols]])
        row = _get_caregiver(cur, me_["agency_id"], uid)
        audit(cur, me_["agency_id"], me_["id"], "create", "caregivers", uid, after=row)
    row["geo_warning"] = warning
    return jsonify(to_json(row)), 201


@api.get("/caregivers/<int:cid>")
@require_role(*STAFF, "caregiver")
def get_caregiver(cid: int):
    me_ = current()
    if me_["role"] == "caregiver" and me_["id"] != cid:
        raise ApiError(403, "sem permissão")
    with get_db().connection() as conn, conn.cursor() as cur:
        return jsonify(to_json(_get_caregiver(cur, me_["agency_id"], cid)))


@api.patch("/caregivers/<int:cid>")
@require_role("admin")
def update_caregiver(cid: int):
    f = Fields(body())
    f.text("name", max_len=120)
    f.phone("phone")
    f.email("email")
    _caregiver_fields(f, creating=False)
    if staff_line() and f.out.get("category") and line_of_category(f.out["category"]) != staff_line():
        f.errors["category"] = "só o dono muda um profissional de central"
    f.check()
    warning = geo.apply_address(f.out)
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        before = _get_caregiver(cur, me_["agency_id"], cid)
        user_cols = {k: v for k, v in f.out.items() if k in ("name", "phone", "email")}
        cg_cols = {k: v for k, v in f.out.items() if k not in user_cols}
        try:
            if user_cols:
                cur.execute(f"UPDATE users SET {', '.join(k + ' = %s' for k in user_cols)}, updated_at = now() "
                            "WHERE id = %s", [*user_cols.values(), cid])
            if cg_cols:
                cur.execute(f"UPDATE caregivers SET {', '.join(k + ' = %s' for k in cg_cols)} WHERE user_id = %s",
                            [*cg_cols.values(), cid])
        except psycopg.errors.UniqueViolation:
            raise ApiError(409, "já existe uma conta com esse telefone ou e-mail") from None
        except psycopg.errors.CheckViolation:
            raise ApiError(422, "dados inconsistentes (técnico e enfermeiro precisam de Coren)") from None
        after = _get_caregiver(cur, me_["agency_id"], cid)
        audit(cur, me_["agency_id"], me_["id"], "update", "caregivers", cid, before=before, after=after)
    after["geo_warning"] = warning
    return jsonify(to_json(after))


@api.put("/caregivers/<int:cid>/availability")
@require_role(*STAFF, "caregiver")
def set_availability(cid: int):
    """Substitui as janelas semanais: {"windows": [{"weekday": 1, "start": "07:00", "end": "19:00"}]}.
    Para virar a noite, use duas janelas (ex.: seg 19:00-24:00 e ter 00:00-07:00)."""
    me_ = current()
    if me_["role"] == "caregiver" and me_["id"] != cid:
        raise ApiError(403, "sem permissão")
    windows = body().get("windows")
    if not isinstance(windows, list) or len(windows) > 50:
        raise ApiError(422, "envie windows: lista de janelas")
    parsed, errors = [], {}
    for i, w in enumerate(windows):
        f = Fields(w if isinstance(w, dict) else {})
        f.integer("weekday", required=True, lo=1, hi=7)
        f.hhmm("start", required=True)
        f.hhmm("end", required=True)
        if not f.errors and f.out["end"] <= f.out["start"]:
            f.errors["end"] = "fim depois do início (use 24:00 para meia-noite)"
        if not f.errors and f.out["start"] >= 1440:
            f.errors["start"] = "início antes de 24:00"
        errors.update({f"windows[{i}].{k}": v for k, v in f.errors.items()})
        parsed.append(f.out)
    if errors:
        raise ApiError(422, "dados inválidos", fields=errors)
    with get_db().connection() as conn, conn.cursor() as cur:
        _get_caregiver(cur, me_["agency_id"], cid)
        cur.execute("DELETE FROM caregiver_availability WHERE caregiver_id = %s", (cid,))
        for w in parsed:
            cur.execute("INSERT INTO caregiver_availability (caregiver_id, weekday, start_minute, end_minute) "
                        "VALUES (%s, %s, %s, %s)", (cid, w["weekday"], w["start"], w["end"]))
        row = _get_caregiver(cur, me_["agency_id"], cid)
        audit(cur, me_["agency_id"], me_["id"], "set_availability", "caregivers", cid,
              after={"availability": row["availability"]})
    return jsonify(row["availability"])


@api.post("/caregivers/<int:cid>/time-off")
@require_role(*STAFF)
def add_time_off(cid: int):
    f = Fields(body())
    f.moment("starts_at", required=True)
    f.moment("ends_at", required=True)
    f.text("reason", max_len=200)
    f.check()
    if f.out["ends_at"] <= f.out["starts_at"]:
        raise ApiError(422, "ends_at deve ser depois de starts_at")
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        _get_caregiver(cur, me_["agency_id"], cid)
        cur.execute("INSERT INTO caregiver_time_off (caregiver_id, starts_at, ends_at, reason) "
                    "VALUES (%s, %s, %s, %s) RETURNING *",
                    (cid, f.out["starts_at"], f.out["ends_at"], f.out.get("reason")))
        row = cur.fetchone()
        # Plantões já escalados no período precisam de outra pessoa: avisamos quais são.
        cur.execute("SELECT id, starts_at, ends_at, status FROM shifts WHERE caregiver_id = %s "
                    "AND status IN ('offered', 'confirmed') AND ends_at > %s AND starts_at < %s ORDER BY starts_at",
                    (cid, row["starts_at"], row["ends_at"]))
        row["affected_shifts"] = cur.fetchall()
        audit(cur, me_["agency_id"], me_["id"], "time_off", "caregivers", cid, after=row)
    return jsonify(to_json(row)), 201


# --------------------------------------------------------------------------- idosos

PATIENT_COLS = ("name", "birth_date", "cpf", "address", "lat", "lng", "geo_source", "care_level", "notes", "status",
                "billing_hourly_cents", "service_line", "billing_visit_cents", "billing_companion_cents",
                "family_schedules")


def _patient_fields(f: Fields, *, creating: bool) -> None:
    f.text("name", required=creating, max_len=120)
    f.day("birth_date")
    f.text("cpf", max_len=14)
    f.text("address", max_len=300)
    f.number("lat", lo=-90, hi=90)
    f.number("lng", lo=-180, hi=180)
    f.text("care_level", max_len=60)
    f.text("notes", max_len=2000)
    f.choice("status", ("active", "paused", "discharged"))
    f.choice("service_line", LINES)  # cuidado (Eça Home Care) ou limpeza (Eça Cleaner)
    f.boolean("family_schedules")  # a família cuida da agenda pelo app (agenda.py)
    if current()["role"] == "admin":  # valor cobrado do cliente: só o admin mexe em dinheiro
        f.integer("billing_hourly_cents", lo=0, hi=100_000_00)
        f.integer("billing_visit_cents", lo=0, hi=100_000_00)
        f.integer("billing_companion_cents", lo=0, hi=100_000_00)


def _public(row: dict) -> dict:
    """A foto do idoso (bytes) não vai no JSON nem no audit_log: vira o endereço dela."""
    from ..elder import photo_url
    row.pop("photo", None)
    row["photo_url"] = photo_url(row)
    return row


def _get_patient(cur: Any, agency_id: int, pid: int) -> dict:
    cur.execute("SELECT * FROM patients WHERE id = %s AND agency_id = %s", (pid, agency_id))
    row = cur.fetchone()
    if row is None:
        raise not_found("idoso")
    guard_line(row["service_line"], "cliente")
    _public(row)
    cur.execute("SELECT id, name, phone, relation, is_responsible, receives_daily_summary, consent_at, "
                "cpf_cnpj, email, is_payer FROM patient_contacts WHERE patient_id = %s "
                "ORDER BY is_payer DESC, is_responsible DESC, id", (pid,))
    row["contacts"] = cur.fetchall()
    return row


@api.get("/patients")
@require_role(*STAFF)
def list_patients():
    """?line=care|cleaning filtra pela linha de serviço."""
    line = view_line()
    rows = get_db().query("SELECT * FROM patients WHERE agency_id = %s AND (%s::text IS NULL OR service_line = %s) "
                          "ORDER BY status, name", (current()["agency_id"], line, line))
    return jsonify(to_json([_public(r) for r in rows]))


@api.post("/patients")
@require_role(*STAFF)
def create_patient():
    f = Fields(body())
    _patient_fields(f, creating=True)
    if staff_line():  # a central só cadastra clientes do próprio serviço
        f.out["service_line"] = staff_line()
    f.check()
    warning = geo.apply_address(f.out)
    me_ = current()
    cols = [c for c in PATIENT_COLS if c in f.out]
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute(f"INSERT INTO patients (agency_id, {', '.join(cols)}) VALUES (%s{', %s' * len(cols)}) "
                    "RETURNING id", [me_["agency_id"], *[f.out[c] for c in cols]])
        pid = cur.fetchone()["id"]
        row = _get_patient(cur, me_["agency_id"], pid)
        audit(cur, me_["agency_id"], me_["id"], "create", "patients", pid, after=row)
    row["geo_warning"] = warning
    return jsonify(to_json(row)), 201


@api.get("/patients/<int:pid>")
@require_role(*STAFF)
def get_patient(pid: int):
    with get_db().connection() as conn, conn.cursor() as cur:
        return jsonify(to_json(_get_patient(cur, current()["agency_id"], pid)))


@api.patch("/patients/<int:pid>")
@require_role(*STAFF)
def update_patient(pid: int):
    f = Fields(body())
    _patient_fields(f, creating=False)
    if staff_line() and f.out.get("service_line", staff_line()) != staff_line():
        f.errors["service_line"] = "só o dono muda um cliente de central"
    f.check()
    if not f.out:
        raise ApiError(422, "nada para alterar")
    warning = geo.apply_address(f.out)
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        before = _get_patient(cur, me_["agency_id"], pid)
        if f.out.get("service_line", before["service_line"]) != before["service_line"]:
            cur.execute("SELECT 1 FROM shifts WHERE patient_id = %s AND starts_at > now() "
                        "AND status NOT IN ('cancelled', 'no_show') LIMIT 1", (pid,))
            if cur.fetchone():
                raise ApiError(409, "há plantões ou visitas futuras na agenda: encerre o plano antes de trocar o serviço")
        cur.execute(f"UPDATE patients SET {', '.join(k + ' = %s' for k in f.out)}, updated_at = now() "
                    "WHERE id = %s", [*f.out.values(), pid])
        after = _get_patient(cur, me_["agency_id"], pid)
        audit(cur, me_["agency_id"], me_["id"], "update", "patients", pid, before=before, after=after)
    after["geo_warning"] = warning
    return jsonify(to_json(after))


def _contact_fields(f: Fields, *, creating: bool) -> None:
    f.text("name", required=creating, max_len=120)
    f.phone("phone")
    f.text("relation", max_len=60)
    f.boolean("is_responsible")
    f.boolean("receives_daily_summary")
    f.boolean("is_payer")
    f.email("email")
    f.text("cpf_cnpj", max_len=18)
    if f.out.get("cpf_cnpj"):
        from ..billing import digits, valid_cpf_cnpj
        if not valid_cpf_cnpj(f.out["cpf_cnpj"]):
            f.errors["cpf_cnpj"] = "CPF ou CNPJ inválido"
        else:
            f.out["cpf_cnpj"] = digits(f.out["cpf_cnpj"])


def _save_contact(cur, pid: int, cid: int | None, out: dict) -> dict:
    if out.get("is_payer"):  # um pagador por idoso
        cur.execute("UPDATE patient_contacts SET is_payer = false WHERE patient_id = %s AND is_payer", (pid,))
    if cid is None:
        cols = list(out)
        cur.execute(f"INSERT INTO patient_contacts (patient_id, {', '.join(cols)}) "
                    f"VALUES (%s{', %s' * len(cols)}) RETURNING *", [pid, *out.values()])
    else:
        if "cpf_cnpj" in out:  # documento novo: o cliente no Asaas precisa ser outro
            out["asaas_customer_id"] = None
        cur.execute(f"UPDATE patient_contacts SET {', '.join(k + ' = %s' for k in out)} "
                    "WHERE id = %s AND patient_id = %s RETURNING *", [*out.values(), cid, pid])
    row = cur.fetchone()
    if row is None:
        raise not_found("contato")
    return row


@api.post("/patients/<int:pid>/contacts")
@require_role(*STAFF)
def add_contact(pid: int):
    f = Fields(body())
    _contact_fields(f, creating=True)
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        _get_patient(cur, me_["agency_id"], pid)
        row = _save_contact(cur, pid, None, f.out)
        audit(cur, me_["agency_id"], me_["id"], "create", "patient_contacts", row["id"], after=row)
    return jsonify(to_json(row)), 201


@api.patch("/patients/<int:pid>/contacts/<int:cid>")
@require_role(*STAFF)
def update_contact(pid: int, cid: int):
    f = Fields(body())
    _contact_fields(f, creating=False)
    f.check()
    if not f.out:
        raise ApiError(422, "nada para alterar")
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        _get_patient(cur, me_["agency_id"], pid)
        row = _save_contact(cur, pid, cid, f.out)
        audit(cur, me_["agency_id"], me_["id"], "update", "patient_contacts", cid, after=row)
    return jsonify(to_json(row))
