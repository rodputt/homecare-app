"""Perfil do profissional: a entrevista do app (foto, respostas prontas e apresentação) e o cartão que
a equipe e a família veem.

Quem vê o perfil: o próprio profissional, a equipe da agência e a família de quem ele atende ou vai atender
(tem plantão marcado com o idoso dela). Nada de telefone, CPF ou valor de hora no cartão."""
from __future__ import annotations

from flask import Response, jsonify, request

from heroku_app import get_db

from .. import profile as P
from ..audit import audit
from ..auth import STAFF, current, require_role
from ..http import ApiError, Fields, body, not_found, to_json
from ..lines import guard_category
from . import api

SELECT = ("SELECT u.id, u.name, c.category, c.bio, c.profile, c.profile_done_at, c.photo_updated_at "
          "FROM caregivers c JOIN users u ON u.id = c.user_id ")


def _mine(cur) -> dict:
    me_ = current()
    cur.execute(SELECT + "WHERE c.user_id = %s", (me_["id"],))
    row = cur.fetchone()
    if row is None:
        raise not_found("profissional")
    return row


def _visible(cur, cid: int) -> dict:
    """O profissional, se quem pede pode vê-lo; senão 404 (não conta que ele existe)."""
    me_ = current()
    cur.execute(SELECT + "WHERE c.user_id = %s AND c.agency_id = %s", (cid, me_["agency_id"]))
    row = cur.fetchone()
    if row is None:
        raise not_found("profissional")
    if me_["role"] in STAFF:
        guard_category(row["category"], "profissional")
        return row
    if me_["role"] == "caregiver" and me_["id"] == cid:
        return row
    if me_["role"] == "family":
        cur.execute("SELECT 1 FROM shifts sh JOIN patient_contacts pc ON pc.patient_id = sh.patient_id "
                    "WHERE pc.user_id = %s AND sh.caregiver_id = %s AND sh.status <> 'cancelled' LIMIT 1",
                    (me_["id"], cid))
        if cur.fetchone():
            return row
    raise not_found("profissional")


def _may_ask(cur, row: dict) -> bool:
    """Só com o perfil incompleto, nunca no meio de um plantão nem na conta da revisão das lojas (o revisor
    precisa cair direto no Hoje, como dizem as notas). O convite no Hoje e no Perfil continua nos dois casos."""
    from ..nativo import review_email
    if row["profile_done_at"] is not None or (current().get("email") or "").lower() == review_email():
        return False
    cur.execute("SELECT 1 FROM shifts WHERE caregiver_id = %s AND status = 'in_progress' LIMIT 1", (row["id"],))
    return cur.fetchone() is None


def _payload(row: dict) -> dict:
    line = P.line_for(row["category"])
    answers = row["profile"] or {}
    return {"line": line, "questions": P.questions_for(line), "answers": answers, "bio": row["bio"],
            "suggested_bio": P.suggest_bio(row["name"], line, answers), "photo_url": P.photo_url(row),
            "done": row["profile_done_at"] is not None, "card": P.card(row)}


@api.get("/my/profile")
@require_role("caregiver")
def my_profile():
    """"ask" diz se a entrevista pode abrir sozinha ao entrar no app."""
    with get_db().connection() as conn, conn.cursor() as cur:
        row = _mine(cur)
        return jsonify(to_json({**_payload(row), "ask": _may_ask(cur, row)}))


@api.put("/my/profile")
@require_role("caregiver")
def save_my_profile():
    """Salva a entrevista aos poucos: {"answers": {...}} junta com o que já havia (null apaga uma resposta),
    "bio" troca a apresentação e "done": true marca o perfil como completo."""
    data = body()
    f = Fields(data)
    f.text("bio", max_len=P.BY_ID["bio"]["max_len"])
    f.boolean("done")
    f.check()
    with get_db().connection() as conn, conn.cursor() as cur:
        row = _mine(cur)
        line = P.line_for(row["category"])
        answers = dict(row["profile"] or {})
        if "answers" in data:
            for k, v in P.clean_answers(data["answers"], line).items():
                if v in (None, []):
                    answers.pop(k, None)
                else:
                    answers[k] = v
        from psycopg.types.json import Jsonb
        sets, args = ["profile = %s"], [Jsonb(answers)]
        if "bio" in data:
            sets.append("bio = %s")
            args.append(f.out.get("bio"))
        if f.out.get("done"):
            sets.append("profile_done_at = COALESCE(profile_done_at, now())")
        cur.execute(f"UPDATE caregivers SET {', '.join(sets)} WHERE user_id = %s", [*args, row["id"]])
        row = _mine(cur)
    return jsonify(to_json(_payload(row)))


@api.post("/my/profile/photo")
@require_role("caregiver")
def save_my_photo():
    request.max_content_length = P.PHOTO_MAX_BYTES
    upload = request.files.get("photo")
    if upload is None:
        raise ApiError(422, "envie a foto no campo photo")
    data = upload.read(P.PHOTO_MAX_BYTES + 1)
    if len(data) > P.PHOTO_MAX_BYTES:
        raise ApiError(413, "foto grande demais (máximo 10 MB)")
    jpeg = P.process_photo(data)
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE caregivers SET photo = %s, photo_updated_at = now() WHERE user_id = %s",
                    (jpeg, current()["id"]))
        row = _mine(cur)
    return jsonify(to_json(_payload(row))), 201


@api.delete("/my/profile/photo")
@require_role("caregiver")
def delete_my_photo():
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE caregivers SET photo = NULL, photo_updated_at = NULL WHERE user_id = %s", (current()["id"],))
        return jsonify(to_json(_payload(_mine(cur))))


@api.get("/caregivers/<int:cid>/profile")
@require_role(*STAFF, "caregiver", "family")
def caregiver_profile(cid: int):
    with get_db().connection() as conn, conn.cursor() as cur:
        return jsonify(to_json(P.card(_visible(cur, cid))))


@api.get("/caregivers/<int:cid>/photo")
@require_role(*STAFF, "caregiver", "family")
def caregiver_photo(cid: int):
    with get_db().connection() as conn, conn.cursor() as cur:
        _visible(cur, cid)
        cur.execute("SELECT photo FROM caregivers WHERE user_id = %s", (cid,))
        photo = cur.fetchone()["photo"]
    if not photo:
        raise not_found("foto")
    # A URL muda quando a foto muda (?v=), então dá para guardar em cache; "private" porque exige login.
    return Response(bytes(photo), mimetype="image/jpeg",
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


@api.post("/caregivers/<int:cid>/profile/reopen")
@require_role("admin")
def reopen_profile(cid: int):
    """A coordenação pede para o profissional refazer a entrevista (a foto e as respostas ficam)."""
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        _visible(cur, cid)
        cur.execute("UPDATE caregivers SET profile_done_at = NULL WHERE user_id = %s", (cid,))
        audit(cur, me_["agency_id"], me_["id"], "update", "caregivers", cid, after={"profile_done_at": None})
        cur.execute(SELECT + "WHERE c.user_id = %s", (cid,))
        return jsonify(to_json(P.card(cur.fetchone())))
