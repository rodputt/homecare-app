"""Execução do plantão pela API: o dia do cuidador, check-in/out, tarefas, notas, fotos e ocorrências."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from flask import jsonify, request

from heroku_app import get_db

from .. import care
from ..auth import STAFF, current, require_role
from ..http import ApiError, Fields, body, to_json
from ..shifts import get_shift
from ..lines import cats_for, staff_line, view_line
from . import api
from .schedule import SHIFT_SELECT


def _shift_for(cur, sid: int, *, lock: bool = False) -> dict:
    me_ = current()
    shift = get_shift(cur, me_["agency_id"], sid, lock=lock)
    if me_["role"] == "caregiver" and shift["caregiver_id"] != me_["id"]:
        raise ApiError(403, "plantão de outra pessoa")
    return shift


@api.get("/my/today")
@require_role("caregiver")
def my_today():
    """Tela inicial do cuidador: plantão atual (com tarefas), convocações pendentes e próximos 7 dias."""
    me_ = current()
    now = datetime.now(timezone.utc)
    with get_db().connection() as conn, conn.cursor() as cur:
        cur_shift = care.current_shift_for(cur, me_["id"], now)
        current_detail = None
        if cur_shift:
            cur.execute(SHIFT_SELECT + "WHERE sh.id = %s", (cur_shift["id"],))
            current_detail = cur.fetchone()
            cur.execute("SELECT address FROM patients WHERE id = %s", (cur_shift["patient_id"],))
            current_detail["patient_address"] = cur.fetchone()["address"]
            current_detail["tasks"] = care.shift_tasks(cur, cur_shift)
            cur.execute("SELECT check_in_at FROM attendances WHERE shift_id = %s", (cur_shift["id"],))
            att = cur.fetchone()
            current_detail["check_in_at"] = att["check_in_at"] if att else None
        cur.execute("SELECT o.id AS offer_id, o.expires_at, sh.id, sh.patient_id, sh.starts_at, sh.ends_at, sh.required_category, "
                    "sh.purpose, sh.family_note, "
                    "p.name AS patient_name FROM shift_offers o JOIN shifts sh ON sh.id = o.shift_id "
                    "JOIN patients p ON p.id = sh.patient_id WHERE o.caregiver_id = %s AND o.response = 'pending' "
                    "AND sh.status = 'offered' ORDER BY sh.starts_at", (me_["id"],))
        offers = cur.fetchall()
        cur.execute(SHIFT_SELECT + "WHERE sh.caregiver_id = %s AND sh.status IN ('confirmed', 'in_progress') "
                    "AND sh.ends_at > %s AND sh.starts_at < %s ORDER BY sh.starts_at",
                    (me_["id"], now, now + timedelta(days=7)))
        upcoming = cur.fetchall()
    return jsonify(to_json({"current": current_detail, "offers": offers, "upcoming": upcoming}))


def _presence_fields() -> Fields:
    f = Fields(body())
    f.number("lat", lo=-90, hi=90)
    f.number("lng", lo=-180, hi=180)
    f.moment("at")
    f.text("reason", max_len=300)
    f.check()
    return f


@api.post("/shifts/<int:sid>/check-in")
@require_role(*STAFF, "caregiver")
def check_in(sid: int):
    """Cuidador: {"lat", "lng"} opcionais. Coordenação ajustando horário: {"at", "reason"}."""
    f = _presence_fields()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = _shift_for(cur, sid, lock=True)
        if me_["role"] != "caregiver" and not f.out.get("at"):
            raise ApiError(422, "a coordenação registra check-in com horário (at) e motivo (reason)")
        done = care.check_in(cur, shift, me_, method="app" if me_["role"] == "caregiver" else "admin",
                             lat=f.out.get("lat"), lng=f.out.get("lng"), at=f.out.get("at"), reason=f.out.get("reason"))
    return jsonify(to_json(done))


@api.post("/shifts/<int:sid>/check-out")
@require_role(*STAFF, "caregiver")
def check_out(sid: int):
    f = _presence_fields()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = _shift_for(cur, sid, lock=True)
        if me_["role"] != "caregiver" and not f.out.get("at"):
            raise ApiError(422, "a coordenação registra check-out com horário (at) e motivo (reason)")
        done = care.check_out(cur, shift, me_, method="app" if me_["role"] == "caregiver" else "admin",
                              lat=f.out.get("lat"), lng=f.out.get("lng"), at=f.out.get("at"), reason=f.out.get("reason"))
    return jsonify(to_json(done))


@api.get("/shifts/<int:sid>/record")
@require_role(*STAFF, "caregiver")
def shift_record(sid: int):
    """Registro do plantão: presença, tarefas, notas e ocorrências."""
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = _shift_for(cur, sid)
        cur.execute("SELECT * FROM attendances WHERE shift_id = %s", (sid,))
        attendance = cur.fetchone()
        tasks = care.shift_tasks(cur, shift)
        cur.execute("SELECT n.id, n.body, n.photo_key IS NOT NULL AS has_photo, n.source, n.created_at, "
                    "u.name AS author FROM care_notes n JOIN users u ON u.id = n.author_id "
                    "WHERE n.shift_id = %s ORDER BY n.created_at", (sid,))
        notes = cur.fetchall()
        cur.execute("SELECT i.*, u.name AS reported_by_name FROM incidents i JOIN users u ON u.id = i.reported_by "
                    "WHERE i.shift_id = %s ORDER BY i.created_at", (sid,))
        incidents = cur.fetchall()
    return jsonify(to_json({"shift": shift, "attendance": attendance, "tasks": tasks, "notes": notes,
                            "incidents": incidents}))


@api.post("/shifts/<int:sid>/tasks/<int:tid>/done")
@require_role("caregiver")
def task_done(sid: int, tid: int):
    f = Fields(body())
    f.text("note", max_len=500)
    f.check()
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = _shift_for(cur, sid)
        care.complete_task(cur, shift, tid, current(), f.out.get("note"))
        return jsonify(to_json(care.shift_tasks(cur, shift)))


NOTE_MAX_BYTES = 11 * 1024 * 1024


@api.post("/shifts/<int:sid>/notes")
@require_role(*STAFF, "caregiver")
def add_note(sid: int):
    me_ = current()
    if request.mimetype == "multipart/form-data":
        # Foto de celular passa fácil do limite geral de 1 MB (create_app). Aqui vale o limite das fotos
        # (S3_MAX_BYTES, 10 MB), com folga para o resto do formulário.
        request.max_content_length = NOTE_MAX_BYTES
        text = (request.form.get("body") or "").strip()[:2000] or None
        upload = request.files.get("photo")
        key = None
        if upload:
            from s3_uploads import StorageNotConfigured, UploadRejected, get_storage
            try:
                key = get_storage().save(upload, folder=f"a{me_['agency_id']}").key
            except UploadRejected as exc:
                raise ApiError(exc.status, exc.message) from None
            except StorageNotConfigured:
                raise ApiError(503, "envio de fotos ainda não configurado") from None
    else:
        f = Fields(body())
        text = f.text("body", required=True, max_len=2000)
        f.check()
        key = None
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = _shift_for(cur, sid)
        note = care.add_note(cur, shift, me_, body=text, photo_key=key,
                             source="app" if me_["role"] == "caregiver" else "admin")
    note["has_photo"] = bool(note.pop("photo_key"))
    return jsonify(to_json(note)), 201


@api.get("/notes/<int:nid>/photo")
@require_role(*STAFF, "caregiver")
def note_photo(nid: int):
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT n.photo_key, sh.caregiver_id FROM care_notes n JOIN shifts sh ON sh.id = n.shift_id "
                    "WHERE n.id = %s AND sh.agency_id = %s", (nid, me_["agency_id"]))
        row = cur.fetchone()
    if row is None or not row["photo_key"] or (me_["role"] == "caregiver" and row["caregiver_id"] != me_["id"]):
        raise ApiError(404, "foto não encontrada")
    from s3_uploads import redirect_to_upload
    return redirect_to_upload(row["photo_key"])


@api.post("/shifts/<int:sid>/incidents")
@require_role(*STAFF, "caregiver")
def add_incident(sid: int):
    f = Fields(body())
    f.choice("severity", ("low", "medium", "high"), required=True)
    f.text("description", required=True, max_len=2000)
    f.check()
    with get_db().connection() as conn, conn.cursor() as cur:
        shift = _shift_for(cur, sid)
        inc = care.add_incident(cur, shift, current(), severity=f.out["severity"], description=f.out["description"])
    return jsonify(to_json(inc)), 201


@api.get("/incidents")
@require_role(*STAFF)
def list_incidents():
    """Ocorrências; ?open=1 só as não resolvidas."""
    me_ = current()
    sql = ("SELECT i.*, u.name AS reported_by_name, p.name AS patient_name, sh.starts_at FROM incidents i "
           "JOIN shifts sh ON sh.id = i.shift_id JOIN patients p ON p.id = sh.patient_id "
           "JOIN users u ON u.id = i.reported_by WHERE sh.agency_id = %s AND sh.required_category = ANY(%s)")
    if request.args.get("open") == "1":
        sql += " AND i.resolved_at IS NULL"
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute(sql + " ORDER BY i.created_at DESC LIMIT 200", (me_["agency_id"], cats_for(view_line())))
        return jsonify(to_json(cur.fetchall()))


@api.post("/incidents/<int:iid>/resolve")
@require_role(*STAFF)
def resolve_incident(iid: int):
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE incidents i SET resolved_at = now() FROM shifts sh WHERE i.id = %s AND sh.id = i.shift_id "
                    "AND sh.agency_id = %s AND sh.required_category = ANY(%s) AND i.resolved_at IS NULL RETURNING i.*",
                    (iid, me_["agency_id"], cats_for(staff_line())))
        row = cur.fetchone()
    if row is None:
        raise ApiError(404, "ocorrência aberta não encontrada")
    return jsonify(to_json(row))
