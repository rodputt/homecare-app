"""Cobrança das famílias (entrada de dinheiro). Só o admin mexe em dinheiro."""
from __future__ import annotations

import os
from datetime import date

from flask import jsonify, request

from heroku_app import get_db

from .. import asaas, billing
from ..audit import audit
from ..auth import current, require_role
from ..http import ApiError, Fields, body, to_json
from ..lines import staff_line, view_line
from . import api


def _range() -> tuple[date, date]:
    try:
        start, end = date.fromisoformat(request.args["start"]), date.fromisoformat(request.args["end"])
    except (KeyError, ValueError):
        raise ApiError(422, "informe start e end (AAAA-MM-DD)") from None
    if end < start:
        raise ApiError(422, "end antes de start")
    return start, end


@api.get("/billing/status")
@require_role("admin")
def billing_status():
    """Como está a ligação com o Asaas: conectado ou não, teste (sandbox) ou produção, webhook e saldo."""
    on = asaas.configured()
    url = _webhook_url()
    webhook, error = None, None
    if on:
        try:
            w = asaas.webhook_state(url)
            webhook = "off" if w is None else ("paused" if w.get("interrupted") or not w.get("enabled") else "on")
        except asaas.AsaasError as exc:
            error = str(exc)
    return jsonify({
        "connected": on, "env": asaas.env() if on else None, "error": error,
        "webhook": webhook, "webhook_url": url,
        "balance_cents": asaas.balance_cents() if on and not error else None,
    })


def _webhook_url() -> str:
    return (os.getenv("BASE_URL") or request.url_root).rstrip("/") + "/webhooks/asaas"


@api.post("/billing/webhook")
@require_role("admin")
def billing_webhook():
    """Liga a baixa automática: cadastra no Asaas o webhook com a URL do app, a senha e os eventos certos."""
    if not asaas.configured():
        raise ApiError(409, "conecte o Asaas antes (ASAAS_API_KEY)")
    me_ = current()
    try:
        w = asaas.ensure_webhook(_webhook_url(), me_.get("email") or "contato@eca.app")
    except asaas.AsaasError as exc:
        raise ApiError(502, f"Asaas: {exc}") from None
    with get_db().connection() as conn, conn.cursor() as cur:
        audit(cur, me_["agency_id"], me_["id"], "asaas:webhook", "agencies", me_["agency_id"],
              after={"url": w.get("url"), "events": len(w.get("events") or [])})
    return jsonify({"ok": True, "webhook": "on"})


@api.get("/billing/preview")
@require_role("admin")
def billing_preview():
    start, end = _range()
    with get_db().connection() as conn, conn.cursor() as cur:
        return jsonify(to_json(billing.preview(cur, current()["agency_id"], start, end, view_line())))


def _period_fields() -> Fields:
    f = Fields(body())
    f.day("starts_on", required=True)
    f.day("ends_on", required=True)
    f.day("due_date", required=True)
    f.check()
    if f.out["ends_on"] < f.out["starts_on"]:
        raise ApiError(422, "fim antes do início")
    if f.out["due_date"] < date.today():
        raise ApiError(422, "vencimento no passado")
    return f


@api.post("/invoices")
@require_role("admin")
def create_invoices():
    """Cria os rascunhos do período: {"starts_on", "ends_on", "due_date", "patient_ids": [...] (opcional)}.
    Sem patient_ids, cria para todos os idosos com horas a cobrar e valor por hora definido."""
    f = _period_fields()
    ids = body().get("patient_ids")
    me_ = current()
    created, skipped = [], []
    with get_db().connection() as conn, conn.cursor() as cur:
        if ids is None:
            rows = billing.preview(cur, me_["agency_id"], f.out["starts_on"], f.out["ends_on"], staff_line())
            ids = [r["patient_id"] for r in rows if not r["invoice"] and r["shifts"]]
        for pid in ids:
            try:
                with conn.transaction():
                    created.append(billing.create_draft(cur, me_["agency_id"], int(pid), f.out["starts_on"],
                                                        f.out["ends_on"], f.out["due_date"], me_))
            except ApiError as exc:
                skipped.append({"patient_id": pid, "reason": exc.message})
    return jsonify(to_json({"created": created, "skipped": skipped})), 201


@api.get("/invoices")
@require_role("admin")
def list_invoices():
    sql = ("SELECT i.*, p.name AS patient_name, p.service_line, c.name AS payer_name FROM invoices i "
           "JOIN patients p ON p.id = i.patient_id LEFT JOIN patient_contacts c ON c.id = i.payer_contact_id "
           "WHERE i.agency_id = %s AND (%s::text IS NULL OR p.service_line = %s)")
    line = view_line()
    params: list = [current()["agency_id"], line, line]
    if request.args.get("status"):
        sql += " AND i.status = %s"
        params.append(request.args["status"])
    rows = get_db().query(sql + " ORDER BY i.created_at DESC LIMIT 200", params)
    return jsonify(to_json(rows))


@api.get("/invoices/<int:iid>")
@require_role("admin")
def get_invoice(iid: int):
    with get_db().connection() as conn, conn.cursor() as cur:
        inv = billing.get_invoice(cur, current()["agency_id"], iid)
        inv["items"] = billing.items(cur, iid)
        return jsonify(to_json(inv))


@api.post("/invoices/<int:iid>/issue")
@require_role("admin")
def issue_invoice(iid: int):
    """Emite a cobrança. Com Asaas: cria cliente e cobrança (repetir não duplica) e manda o link à família.
    Sem Asaas: fica pendente para baixa manual."""
    me_ = current()
    db = get_db()
    with db.connection() as conn, conn.cursor() as cur:
        inv = billing.get_invoice(cur, me_["agency_id"], iid, lock=True)
        if inv["status"] not in ("draft", "unknown"):
            raise ApiError(409, f"fatura {inv['status']} não pode ser emitida")
        if not asaas.configured():
            cur.execute("UPDATE invoices SET status = 'pending', method = 'manual', issued_by = %s, issued_at = now(), "
                        "error = NULL WHERE id = %s", (me_["id"], iid))
            audit(cur, me_["agency_id"], me_["id"], "invoice:issue_manual", "invoices", iid)
            inv = billing.get_invoice(cur, me_["agency_id"], iid)
            billing.notify_family(cur, inv)
            return jsonify(to_json(inv))
        payer = billing._payer(cur, inv["patient_id"])
        problem = billing.payer_problem(payer)
        if problem:
            raise ApiError(422, f"{inv['patient_name']}: {problem} (cadastre no idoso, em Família e contatos)")
        cur.execute("UPDATE invoices SET status = 'unknown', method = 'asaas', payer_contact_id = %s, issued_by = %s, "
                    "issued_at = now(), error = NULL WHERE id = %s", (payer["id"], me_["id"], iid))
        audit(cur, me_["agency_id"], me_["id"], "invoice:issue", "invoices", iid)
        cur.execute("SELECT name FROM agencies WHERE id = %s", (me_["agency_id"],))
        agency = cur.fetchone()["name"]
    try:
        customer = payer["asaas_customer_id"] or asaas.ensure_customer(
            name=payer["name"], cpf_cnpj=billing.digits(payer["cpf_cnpj"]), email=payer.get("email"),
            phone=payer.get("phone"), reference=f"contact:{payer['id']}")
        hours = f"{inv['minutes'] / 60:.1f}".replace(".", ",")
        data = asaas.create_payment(
            customer=customer, value_cents=inv["amount_cents"], due_date=inv["due_date"].isoformat(),
            description=(f"{agency}: cuidado de {inv['patient_name']}, {inv['starts_on']:%d/%m} a "
                         f"{inv['ends_on']:%d/%m/%Y} ({hours} h)"), reference=f"invoice:{iid}")
        pix = asaas.pix_copy_paste(str(data["id"]))
    except asaas.AsaasError as exc:
        with db.connection() as conn, conn.cursor() as cur:
            cur.execute("UPDATE invoices SET status = %s, error = %s WHERE id = %s",
                        ("unknown" if exc.uncertain else "draft", str(exc)[:300], iid))
        raise ApiError(502, f"Asaas: {exc}" + (" (tente de novo: o app confere antes para não cobrar duas vezes)"
                                               if exc.uncertain else "")) from None
    with db.connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE patient_contacts SET asaas_customer_id = %s WHERE id = %s", (customer, payer["id"]))
        cur.execute("UPDATE invoices SET status = 'pending', provider_id = %s, provider_status = %s, invoice_url = %s, "
                    "pix_payload = %s WHERE id = %s", (str(data["id"]), data.get("status"), data.get("invoiceUrl"), pix, iid))
        if str(data.get("status")) in billing.PAID_STATUSES:
            billing.apply_payment_event(cur, "PAYMENT_RECEIVED", data)
        inv = billing.get_invoice(cur, me_["agency_id"], iid)
        billing.notify_family(cur, inv)
        return jsonify(to_json(inv))


@api.post("/invoices/<int:iid>/mark-paid")
@require_role("admin")
def mark_invoice_paid(iid: int):
    """Baixa manual (a família pagou por fora): {"reference": "comprovante, Pix, etc."}."""
    f = Fields(body())
    f.text("reference", required=True, max_len=200)
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        inv = billing.get_invoice(cur, me_["agency_id"], iid, lock=True)
        if inv["status"] not in ("pending", "overdue", "unknown"):
            raise ApiError(409, f"fatura {inv['status']} não pode receber baixa")
        cur.execute("UPDATE invoices SET status = 'paid', paid_at = now(), reference = %s WHERE id = %s",
                    (f.out["reference"], iid))
        audit(cur, me_["agency_id"], me_["id"], "invoice:mark_paid", "invoices", iid, after=f.out)
        return jsonify(to_json(billing.get_invoice(cur, me_["agency_id"], iid)))


@api.post("/invoices/<int:iid>/cancel")
@require_role("admin")
def cancel_invoice(iid: int):
    """Cancela (e apaga a cobrança no Asaas, se houver). Os plantões voltam a poder ser cobrados."""
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        inv = billing.get_invoice(cur, me_["agency_id"], iid, lock=True)
        if inv["status"] not in ("draft", "pending", "overdue", "unknown"):
            raise ApiError(409, f"fatura {inv['status']} não pode ser cancelada")
        if inv["provider_id"] and asaas.configured():
            try:
                asaas.delete_payment(inv["provider_id"])
            except asaas.AsaasError as exc:
                raise ApiError(502, f"Asaas: {exc}") from None
        cur.execute("UPDATE invoices SET status = 'cancelled' WHERE id = %s", (iid,))
        cur.execute("UPDATE invoice_items SET active = false WHERE invoice_id = %s", (iid,))
        audit(cur, me_["agency_id"], me_["id"], "invoice:cancel", "invoices", iid)
    return jsonify({"ok": True})


@api.post("/invoices/<int:iid>/simulate-payment")
@require_role("admin")
def simulate_invoice_payment(iid: int):
    """Só no sandbox do Asaas: simula a família pagando. O status chega pelo webhook, como na vida real."""
    if not asaas.configured() or asaas.env() != "sandbox":
        raise ApiError(409, "simulação só com o Asaas em modo sandbox")
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        inv = billing.get_invoice(cur, me_["agency_id"], iid)
    if not inv["provider_id"]:
        raise ApiError(409, "emita a cobrança antes de simular o pagamento")
    try:
        data = asaas.sandbox_confirm(inv["provider_id"])
    except asaas.AsaasError as exc:
        raise ApiError(502, f"Asaas: {exc}") from None
    with get_db().connection() as conn, conn.cursor() as cur:
        if str(data.get("status")) in billing.PAID_STATUSES:
            billing.apply_payment_event(cur, "PAYMENT_CONFIRMED", data)
        return jsonify(to_json(billing.get_invoice(cur, me_["agency_id"], iid)))
