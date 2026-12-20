"""O app nativo (iPhone, depois Android) e o que as lojas pedem do site.

O app é uma casca nativa em volta destas mesmas páginas (pasta ios/). Ele se apresenta com
`EcaApp-iOS/<versão>` no User-Agent; com isso o site esconde a própria barra de abas (o app tem a
dele), tira o botão do Google (o Google recusa login dentro de app) e mostra a entrada da revisão.

Também ficam aqui as páginas que a Apple e o Google exigem de qualquer app: privacidade, termos,
suporte e a exclusão da conta pelo próprio app (diretriz 5.1.1(v) da Apple).
"""
from __future__ import annotations

import hmac
import os
import re
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, jsonify, render_template, request, session

from heroku_app import get_db

from .audit import audit
from .auth import current, load_user, require_role, start_session
from .http import ApiError, body, csrf_guard

bp = Blueprint("nativo", __name__)

APP_AGENT = re.compile(r"\bEcaApp-(iOS|Android)/")
TERMS_VERSION = "2026-12-19"
# Conta usada pela revisão das lojas: a cuidadora de demonstração do seed.py.
REVIEW_EMAIL_DEFAULT = "ana@homecare.test"


def is_app() -> bool:
    return bool(APP_AGENT.search(request.headers.get("User-Agent", "")))


@bp.app_context_processor
def _inject():
    return {"nativo": is_app(), "support_email": os.getenv("SUPPORT_EMAIL", "").strip(),
            "company_name": os.getenv("COMPANY_LEGAL_NAME", "").strip(), "terms_version": TERMS_VERSION}


# --------------------------------------------------------------------------- páginas públicas

@bp.get("/privacidade")
def privacy():
    return render_template("legal/privacidade.html")


@bp.get("/termos")
def terms():
    return render_template("legal/termos.html")


@bp.get("/suporte")
def support():
    return render_template("legal/suporte.html", user=load_user())


@bp.get("/conta")
def account():
    user = load_user()
    if user is None:
        from flask import redirect
        return redirect("/entrar")
    return render_template("legal/conta.html", user=user)


# --------------------------------------------------------------------------- exclusão da conta

@bp.post("/conta/excluir")
@require_role("caregiver", "family")
def delete_account():
    """Exclui a conta de quem está logado. A pessoa perde o acesso na hora e os dados pessoais que não
    precisamos guardar são apagados. O que a lei manda guardar (registros do contrato de trabalho, ponto e
    pagamentos do cuidador; o prontuário do idoso) fica guardado pelo prazo legal, sem acesso pela conta."""
    csrf_guard()
    data = body()
    if str(data.get("confirm", "")).strip().upper() != "EXCLUIR":
        raise ApiError(400, "escreva EXCLUIR para confirmar")
    me_ = current()
    if me_["email"] and me_["email"].lower() == review_email():
        # A conta da revisão das lojas volta a cada entrada; aqui só sai da sessão.
        session.clear()
        return jsonify({"ok": True, "next": "/entrar?excluida=1"})
    with get_db().connection() as conn, conn.cursor() as cur:
        uid = me_["id"]
        if me_["role"] == "caregiver":
            cur.execute("UPDATE caregivers SET share_location = false, last_lat = NULL, last_lng = NULL, "
                        "last_accuracy_m = NULL, last_seen_at = NULL, last_source = NULL, active = false, "
                        "address = NULL, lat = NULL, lng = NULL WHERE user_id = %s", (uid,))
            # Plantões futuros voltam a ser buracos na escala, para a coordenação cobrir.
            cur.execute("UPDATE shift_offers SET response = 'withdrawn' WHERE caregiver_id = %s AND response = 'pending'",
                        (uid,))
            cur.execute("UPDATE shifts SET status = 'open', caregiver_id = NULL, updated_at = now() "
                        "WHERE caregiver_id = %s AND status IN ('offered', 'confirmed') AND starts_at > now()", (uid,))
        name = me_["name"]
        if me_["role"] == "family":
            # Deixa de receber o resumo diário e some do cadastro de contatos do idoso.
            cur.execute("UPDATE patient_contacts SET user_id = NULL, receives_daily_summary = false, phone = NULL, "
                        "name = 'Familiar (conta excluída)' WHERE user_id = %s", (uid,))
            name = "Conta excluída"
        # Sem acesso e sem meios de contato. O nome do cuidador fica, porque aparece no ponto e na folha,
        # que a lei manda guardar. O endereço abaixo não existe (.invalid) e só cumpre a regra da tabela.
        cur.execute("UPDATE users SET status = 'disabled', name = %s, email = %s, phone = NULL, google_sub = NULL, "
                    "password_hash = NULL, updated_at = now() WHERE id = %s",
                    (name, f"excluida-{uid}@conta.invalid", uid))
        audit(cur, me_["agency_id"], uid, "account:self_delete", "users", uid)
    session.clear()
    return jsonify({"ok": True, "next": "/entrar?excluida=1"})


# --------------------------------------------------------------------------- entrada da revisão das lojas

def review_email() -> str:
    return (os.getenv("REVIEW_EMAIL") or REVIEW_EMAIL_DEFAULT).strip().lower()


def _code(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


# ---- contas de teste dentro do app, só para quem tem o DEMO_CODE

DEMO_COOKIE = "eca_demo"


def demo_code() -> str:
    """O DEMO_CODE normalizado, ou vazio se faltar, for curto (abre até a conta de admin de teste) ou for
    igual ao REVIEW_CODE: o revisor da loja nunca pode ver a lista."""
    code = _code(os.getenv("DEMO_CODE", ""))
    return code if len(code) >= 12 and code != _code(os.getenv("REVIEW_CODE", "")) else ""


def _demo_pass(code: str) -> str:
    return hmac.new(str(current_app.secret_key).encode(), f"demo:{code}".encode(), "sha256").hexdigest()


def demo_unlocked() -> bool:
    """Este aparelho já digitou o DEMO_CODE. Fica num cookie próprio, e não na sessão, para continuar valendo
    ao sair e trocar de conta. Trocar ou apagar o DEMO_CODE cancela na hora."""
    code = demo_code()
    return bool(code) and hmac.compare_digest(request.cookies.get(DEMO_COOKIE, "").encode(), _demo_pass(code).encode())


@bp.post("/app/revisao")
def review_sign_in():
    """A Apple e o Google precisam entrar sem WhatsApp. Um código (REVIEW_CODE, só nas notas da revisão)
    abre a conta da cuidadora de demonstração, com um plantão confirmado para agora, pronto para o check-in."""
    csrf_guard()
    expected = _code(os.getenv("REVIEW_CODE", ""))
    given = _code(str(body().get("code", "")))
    demo = demo_code()
    if demo and hmac.compare_digest(given.encode(), demo.encode()):
        res = jsonify({"next": "/entrar"})
        res.set_cookie(DEMO_COOKIE, _demo_pass(demo), max_age=30 * 86400, httponly=True, samesite="Lax",
                       secure=request.is_secure)
        return res
    if len(expected) < 8 or not hmac.compare_digest(given.encode(), expected.encode()):
        raise ApiError(403, "Código de revisão inválido.")
    rows = get_db().query("SELECT id, agency_id, role, name, email, phone, status FROM users "
                          "WHERE lower(email) = %s AND role = 'caregiver'", (review_email(),))
    if not rows:
        raise ApiError(503, "A conta de revisão não existe. Rode python seed.py.")
    user = rows[0]
    with get_db().connection() as conn, conn.cursor() as cur:
        if user["status"] != "active":
            cur.execute("UPDATE users SET status = 'active' WHERE id = %s", (user["id"],))
            user["status"] = "active"
        ensure_review_shift(cur, user)
    start_session(user)
    return jsonify({"next": "/app"})


def ensure_review_shift(cur, user: dict) -> int | None:
    """Garante um plantão confirmado começando agora, para o revisor fazer check-in, tarefas e check-out."""
    now = datetime.now(timezone.utc)
    cur.execute("SELECT id FROM shifts WHERE caregiver_id = %s AND status IN ('confirmed', 'in_progress') "
                "AND starts_at <= %s AND ends_at > %s ORDER BY starts_at LIMIT 1",
                (user["id"], now + timedelta(minutes=30), now))
    row = cur.fetchone()
    if row:
        return row["id"]
    # Plantões da revisão anterior, inclusive o que já teve check-out, saem do caminho (só a conta de
    # demonstração): sem isso, quem entra de novo no mesmo dia fica sem plantão para testar.
    cur.execute("UPDATE shifts SET status = 'cancelled', cancel_reason = 'revisão: novo plantão' "
                "WHERE caregiver_id = %s AND status IN ('open', 'offered', 'confirmed', 'completed') "
                "AND tstzrange(starts_at, ends_at) && tstzrange(%s, %s)",
                (user["id"], now - timedelta(minutes=5), now + timedelta(hours=6)))
    cur.execute("SELECT p.id FROM patients p WHERE p.agency_id = %s AND p.status = 'active' "
                "ORDER BY (SELECT count(*) FROM patient_contacts c WHERE c.patient_id = p.id AND c.user_id IS NOT NULL) DESC, "
                "p.id LIMIT 1", (user["agency_id"],))
    patient = cur.fetchone()
    if patient is None:
        return None
    starts = now - timedelta(minutes=5)
    cur.execute("SAVEPOINT review_shift")
    try:
        cur.execute("INSERT INTO shifts (agency_id, patient_id, starts_at, ends_at, required_category, caregiver_id, status) "
                    "VALUES (%s, %s, %s, %s, 'cuidador', %s, 'confirmed') RETURNING id",
                    (user["agency_id"], patient["id"], starts, starts + timedelta(hours=6), user["id"]))
    except Exception:  # sobreposição com um plantão em andamento ou já feito: fica sem plantão novo
        cur.execute("ROLLBACK TO SAVEPOINT review_shift")
        current_app.logger.warning("revisão: não foi possível criar o plantão de demonstração")
        return None
    return cur.fetchone()["id"]
