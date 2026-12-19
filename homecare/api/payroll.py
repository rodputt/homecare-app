"""Pagamentos: itens a pagar, aprovação, períodos, exportação para o contador, repasses e contestações."""
from __future__ import annotations

import csv
import io

from flask import Response, jsonify, request

from heroku_app import get_db

from .. import asaas
from ..audit import audit
from ..auth import STAFF, current, require_role
from ..http import ApiError, Fields, body, query_int, to_json
from ..payouts import (adjust_item, approve_items, close_period, create_payouts, fail, finalize, get_payout,
                       period_summary)
from ..lines import cats_for, guard_category, guard_line, line_of_user, staff_line, view_line
from ..scheduling import LINES
from . import api

ITEM_SELECT = ("SELECT pi.*, u.name AS caregiver_name, sh.starts_at, sh.ends_at, p.name AS patient_name "
               "FROM pay_items pi JOIN users u ON u.id = pi.caregiver_id LEFT JOIN shifts sh ON sh.id = pi.shift_id "
               "LEFT JOIN patients p ON p.id = sh.patient_id ")


@api.get("/pay-items")
@require_role(*STAFF, "caregiver")
def list_pay_items():
    """Filtros: status, caregiver_id, period_id. O cuidador vê só os seus."""
    me_ = current()
    sql = ITEM_SELECT + "WHERE pi.agency_id = %s AND pi.caregiver_id IN (SELECT user_id FROM caregivers WHERE category = ANY(%s))"
    params: list = [me_["agency_id"], cats_for(None if me_["role"] == "caregiver" else view_line())]
    cid = me_["id"] if me_["role"] == "caregiver" else query_int("caregiver_id")
    if cid is not None:
        sql += " AND pi.caregiver_id = %s"
        params.append(cid)
    status = request.args.get("status")
    if status:
        sql += " AND pi.status = %s"
        params.append(status)
    period = query_int("period_id")
    if period is not None:
        sql += " AND pi.pay_period_id = %s"
        params.append(period)
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute(sql + " ORDER BY sh.starts_at DESC NULLS LAST, pi.id DESC LIMIT 500", params)
        return jsonify(to_json(cur.fetchall()))


@api.post("/pay-items/approve")
@require_role(*STAFF)
def approve():
    ids = body().get("ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        raise ApiError(422, "ids: lista de números")
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        n = approve_items(cur, me_["agency_id"], ids, me_)
    return jsonify({"approved": n})


@api.post("/pay-items/<int:iid>/adjust")
@require_role("admin")
def adjust(iid: int):
    f = Fields(body())
    f.integer("minutes", required=True, lo=0, hi=1440)
    f.text("reason", required=True, max_len=300)
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM pay_items WHERE id = %s AND agency_id = %s FOR UPDATE", (iid, me_["agency_id"]))
        item = cur.fetchone()
        if item is None:
            raise ApiError(404, "item não encontrado")
        cur.execute("SELECT category FROM caregivers WHERE user_id = %s", (item["caregiver_id"],))
        guard_category(cur.fetchone()["category"], "item")
        return jsonify(to_json(adjust_item(cur, item, f.out["minutes"], f.out["reason"], me_)))


# --------------------------------------------------------------------------- períodos

def _period(cur, agency_id: int, pid: int, lock: bool = False) -> dict:
    cur.execute("SELECT * FROM pay_periods WHERE id = %s AND agency_id = %s" + (" FOR UPDATE" if lock else ""),
                (pid, agency_id))
    row = cur.fetchone()
    if row is None:
        raise ApiError(404, "período não encontrado")
    guard_line(row["service_line"], "período")
    return row


@api.get("/pay-periods")
@require_role("admin")
def list_periods():
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        line = view_line()
        cur.execute("SELECT * FROM pay_periods WHERE agency_id = %s AND (%s::text IS NULL OR service_line = %s) "
                    "ORDER BY starts_on DESC, service_line", (me_["agency_id"], line, line))
        return jsonify(to_json(cur.fetchall()))


@api.post("/pay-periods")
@require_role("admin")
def create_period():
    f = Fields(body())
    f.day("starts_on", required=True)
    f.day("ends_on", required=True)
    f.choice("service_line", LINES)  # de qual central (o dono escolhe; quem é de uma central, só a sua)
    f.check()
    if f.out["ends_on"] < f.out["starts_on"] or (f.out["ends_on"] - f.out["starts_on"]).days > 31:
        raise ApiError(422, "período de 1 a 32 dias")
    me_ = current()
    line = staff_line() or f.out.get("service_line") or "care"
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM pay_periods WHERE agency_id = %s AND service_line = %s AND starts_on <= %s "
                    "AND ends_on >= %s", (me_["agency_id"], line, f.out["ends_on"], f.out["starts_on"]))
        if cur.fetchone():
            raise ApiError(409, "já existe período cobrindo essas datas")
        cur.execute("INSERT INTO pay_periods (agency_id, starts_on, ends_on, service_line) VALUES (%s, %s, %s, %s) "
                    "RETURNING *", (me_["agency_id"], f.out["starts_on"], f.out["ends_on"], line))
        row = cur.fetchone()
        audit(cur, me_["agency_id"], me_["id"], "pay_period:create", "pay_periods", row["id"])
    return jsonify(to_json(row)), 201


@api.get("/pay-periods/<int:pid>")
@require_role("admin")
def get_period(pid: int):
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        period = _period(cur, me_["agency_id"], pid)
        summary = period_summary(cur, pid)
        cur.execute("SELECT py.*, u.name AS caregiver_name FROM payouts py JOIN users u ON u.id = py.caregiver_id "
                    "WHERE py.pay_period_id = %s ORDER BY py.id", (pid,))
        payouts = cur.fetchall()
    for p in payouts:
        p["pix_key"] = _mask(p["pix_key"])
    return jsonify(to_json({"period": period, "caregivers": summary, "payouts": payouts,
                            "asaas_configured": asaas.configured()}))


def _mask(key: str | None) -> str | None:
    if not key:
        return key
    return key[:3] + "•" * max(len(key) - 6, 3) + key[-3:]


@api.post("/pay-periods/<int:pid>/close")
@require_role("admin")
def close(pid: int):
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        return jsonify(to_json(close_period(cur, _period(cur, me_["agency_id"], pid, lock=True), me_)))


@api.get("/pay-periods/<int:pid>/export")
@require_role("admin")
def export(pid: int):
    """CSV para o contador (separador ;, valores em reais com vírgula)."""
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        period = _period(cur, me_["agency_id"], pid)
        rows = period_summary(cur, pid)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["cuidador", "cpf", "contrato", "plantoes", "horas", "remuneracao", "ferias", "um_terco_ferias",
                "decimo_terceiro", "dsr", "total_bruto"])

    def money(c: int) -> str:
        return f"{c / 100:.2f}".replace(".", ",")
    for r in rows:
        w.writerow([_safe(r["name"]), r["cpf"] or "", r["employment_type"], r["items"],
                    f"{r['minutes'] / 60:.2f}".replace(".", ","), money(r["base_cents"]), money(r["vacation_cents"]),
                    money(r["vacation_bonus_cents"]), money(r["thirteenth_cents"]), money(r["dsr_cents"]),
                    money(r["total_cents"])])
    name = f"folha_{period['starts_on']}_{period['ends_on']}.csv"
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


def _safe(text: str) -> str:
    """Evita fórmula ao abrir o CSV no Excel."""
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


# --------------------------------------------------------------------------- repasses

@api.post("/pay-periods/<int:pid>/payouts")
@require_role("admin")
def new_payouts(pid: int):
    """{"payouts": [{"caregiver_id": 7, "net_cents": 120000, "method": "asaas"|"manual"}]}: o líquido vem da folha."""
    entries = body().get("payouts")
    if not isinstance(entries, list) or not entries:
        raise ApiError(422, "payouts: lista")
    clean = []
    for i, e in enumerate(entries if isinstance(entries, list) else []):
        f = Fields(e if isinstance(e, dict) else {})
        f.integer("caregiver_id", required=True, lo=1)
        f.integer("net_cents", required=True, lo=1, hi=10_000_000)
        f.choice("method", ("asaas", "manual"))
        f.check(prefix=f"payouts[{i}].")
        clean.append(f.out)
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        created = create_payouts(cur, _period(cur, me_["agency_id"], pid, lock=True), clean, me_)
    return jsonify(to_json(created)), 201


@api.post("/payouts/<int:oid>/send")
@require_role("admin")
def send_payout(oid: int):
    """Envia o Pix pelo Asaas. Em duas etapas: marca como processing antes de chamar o Asaas, para que dois
    cliques nunca gerem duas transferências."""
    if not asaas.configured():
        raise ApiError(409, "Asaas não configurado (ASAAS_API_KEY): pague por fora e use mark-paid")
    me_ = current()
    db = get_db()
    with db.connection() as conn, conn.cursor() as cur:
        p = get_payout(cur, me_["agency_id"], oid)
        if p["method"] != "asaas" or p["status"] != "pending":
            raise ApiError(409, f"pagamento {p['status']} ({p['method']}) não pode ser enviado")
        cur.execute("UPDATE payouts SET status = 'processing', sent_by = %s, sent_at = now() WHERE id = %s",
                    (me_["id"], oid))
        audit(cur, me_["agency_id"], me_["id"], "payout:send", "payouts", oid)
        cur.execute("SELECT name FROM agencies WHERE id = %s", (me_["agency_id"],))
        agency = cur.fetchone()["name"]
    try:
        data = asaas.create_pix_transfer(value_cents=p["net_cents"], pix_key=p["pix_key"],
                                         pix_key_type=p["pix_key_type"], description=f"{agency} pagamento {oid}",
                                         external_reference=f"payout:{oid}")
    except asaas.AsaasError as exc:
        with db.connection() as conn, conn.cursor() as cur:
            p = get_payout(cur, me_["agency_id"], oid)
            if exc.uncertain:
                cur.execute("UPDATE payouts SET status = 'unknown', error = %s WHERE id = %s", (str(exc)[:300], oid))
            else:
                fail(cur, p, str(exc), me_["id"])
        raise ApiError(502, f"Asaas: {exc}" + (" (confira no painel do Asaas antes de tentar de novo)"
                                               if exc.uncertain else "")) from None
    with db.connection() as conn, conn.cursor() as cur:
        p = get_payout(cur, me_["agency_id"], oid)
        status = str(data.get("status", ""))
        cur.execute("UPDATE payouts SET provider_id = %s, provider_status = %s, receipt_url = %s WHERE id = %s "
                    "RETURNING *", (str(data.get("id")), status, data.get("transactionReceiptUrl"), oid))
        p = cur.fetchone()
        if asaas.STATUS_MAP.get(status) == "done":
            finalize(cur, p, me_["id"])
        elif asaas.STATUS_MAP.get(status) == "failed":
            fail(cur, p, str(data.get("failReason") or status), me_["id"])
        cur.execute("SELECT * FROM payouts WHERE id = %s", (oid,))
        return jsonify(to_json(cur.fetchone()))


@api.post("/payouts/<int:oid>/mark-paid")
@require_role("admin")
def mark_paid(oid: int):
    """Pagamento feito fora do app (ou confirmado no painel do Asaas): {"reference": "id do Pix / comprovante"}."""
    f = Fields(body())
    f.text("reference", required=True, max_len=200)
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        p = get_payout(cur, me_["agency_id"], oid)
        if p["status"] not in ("pending", "unknown", "processing") or (p["status"] == "pending" and p["method"] != "manual"):
            raise ApiError(409, f"pagamento {p['status']} não pode ser marcado como pago")
        cur.execute("UPDATE payouts SET reference = %s, sent_by = coalesce(sent_by, %s), sent_at = coalesce(sent_at, now()) "
                    "WHERE id = %s RETURNING *", (f.out["reference"], me_["id"], oid))
        finalize(cur, cur.fetchone(), me_["id"])
        cur.execute("SELECT * FROM payouts WHERE id = %s", (oid,))
        return jsonify(to_json(cur.fetchone()))


@api.post("/payouts/<int:oid>/cancel")
@require_role("admin")
def cancel_payout(oid: int):
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        p = get_payout(cur, me_["agency_id"], oid)
        if p["status"] != "pending":
            raise ApiError(409, "só pagamento ainda não enviado pode ser cancelado")
        cur.execute("UPDATE payouts SET status = 'cancelled' WHERE id = %s", (oid,))
        cur.execute("UPDATE pay_items SET payout_id = NULL WHERE payout_id = %s", (oid,))
        audit(cur, me_["agency_id"], me_["id"], "payout:cancel", "payouts", oid)
    return jsonify({"ok": True})


# --------------------------------------------------------------------------- contestações

@api.post("/disputes")
@require_role(*STAFF, "caregiver")
def open_dispute():
    """O cuidador contesta horas ou valor de um plantão: {"pay_item_id" ou "shift_id", "reason"}."""
    f = Fields(body())
    f.integer("pay_item_id", lo=1)
    f.integer("shift_id", lo=1)
    f.text("reason", required=True, max_len=1000)
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        item = None
        if f.out.get("pay_item_id"):
            cur.execute("SELECT * FROM pay_items WHERE id = %s AND agency_id = %s FOR UPDATE",
                        (f.out["pay_item_id"], me_["agency_id"]))
            item = cur.fetchone()
        elif f.out.get("shift_id"):
            cur.execute("SELECT * FROM pay_items WHERE shift_id = %s AND agency_id = %s AND status <> 'void' "
                        "ORDER BY id DESC LIMIT 1 FOR UPDATE", (f.out["shift_id"], me_["agency_id"]))
            item = cur.fetchone()
        else:
            raise ApiError(422, "informe pay_item_id ou shift_id")
        if item is None:
            raise ApiError(404, "item a pagar não encontrado")
        if me_["role"] == "caregiver" and item["caregiver_id"] != me_["id"]:
            raise ApiError(403, "item de outra pessoa")
        if item["status"] not in ("pending", "approved") or item["payout_id"]:
            raise ApiError(409, "este item não pode mais ser contestado aqui: fale com a coordenação")
        cur.execute("UPDATE pay_items SET status = 'disputed' WHERE id = %s", (item["id"],))
        cur.execute("INSERT INTO disputes (agency_id, shift_id, pay_item_id, opened_by, reason) "
                    "VALUES (%s, %s, %s, %s, %s) RETURNING *",
                    (me_["agency_id"], item["shift_id"], item["id"], me_["id"], f.out["reason"]))
        d = cur.fetchone()
        from ..messages import notify_staff
        notify_staff(cur, me_["agency_id"], f"{me_['name']} contestou um pagamento: {f.out['reason'][:300]}",
                     f"dispute:{d['id']}", line=line_of_user(cur, item["caregiver_id"]))
        audit(cur, me_["agency_id"], me_["id"], "dispute:open", "disputes", d["id"])
    return jsonify(to_json(d)), 201


@api.get("/disputes")
@require_role(*STAFF, "caregiver")
def list_disputes():
    me_ = current()
    sql = ("SELECT d.*, u.name AS opened_by_name, pi.minutes, pi.total_cents FROM disputes d "
           "JOIN users u ON u.id = d.opened_by LEFT JOIN pay_items pi ON pi.id = d.pay_item_id WHERE d.agency_id = %s "
           "AND d.opened_by IN (SELECT user_id FROM caregivers WHERE category = ANY(%s))")
    params: list = [me_["agency_id"], cats_for(None if me_["role"] == "caregiver" else view_line())]
    if me_["role"] == "caregiver":
        sql += " AND d.opened_by = %s"
        params.append(me_["id"])
    if request.args.get("open") == "1":
        sql += " AND d.status = 'open'"
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute(sql + " ORDER BY d.id DESC LIMIT 200", params)
        return jsonify(to_json(cur.fetchall()))


@api.post("/disputes/<int:did>/resolve")
@require_role("admin")
def resolve_dispute(did: int):
    """{"accepted": true, "minutes": 300, "resolution": "..."}: aceita corrige o item; recusada devolve como estava."""
    f = Fields(body())
    accepted = f.boolean("accepted")
    f.integer("minutes", lo=0, hi=1440)
    f.text("resolution", required=True, max_len=1000)
    if accepted is None:
        f.errors["accepted"] = "obrigatório"
    if accepted and f.out.get("minutes") is None:
        f.errors["minutes"] = "informe as horas corretas (em minutos)"
    f.check()
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM disputes WHERE id = %s AND agency_id = %s AND status = 'open' FOR UPDATE",
                    (did, me_["agency_id"]))
        d = cur.fetchone()
        if d is None:
            raise ApiError(404, "contestação aberta não encontrada")
        cur.execute("SELECT category FROM caregivers WHERE user_id = %s", (d["opened_by"],))
        cg = cur.fetchone()
        guard_category(cg and cg["category"], "contestação")
        cur.execute("SELECT * FROM pay_items WHERE id = %s FOR UPDATE", (d["pay_item_id"],))
        item = cur.fetchone()
        cur.execute("SELECT 1 FROM audit_log WHERE entity = 'pay_items' AND entity_id = %s AND action = 'pay_item:approve'",
                    (item["id"],))
        previous = "approved" if cur.fetchone() else "pending"
        cur.execute("UPDATE pay_items SET status = %s WHERE id = %s", (previous, item["id"]))
        item["status"] = previous
        if accepted:
            adjust_item(cur, item, f.out["minutes"], f"contestação {did}: {f.out['resolution']}", me_)
        cur.execute("UPDATE disputes SET status = %s, resolution = %s, resolved_by = %s, resolved_at = now() "
                    "WHERE id = %s RETURNING *", ("accepted" if accepted else "rejected", f.out["resolution"],
                                                 me_["id"], did))
        out = cur.fetchone()
        cur.execute("SELECT phone FROM users WHERE id = %s", (d["opened_by"],))
        from ..messages import enqueue
        enqueue(cur, phone=cur.fetchone()["phone"], kind="pay_update", agency_id=me_["agency_id"], user_id=d["opened_by"],
                params={"text": f"Sua contestação foi {'aceita' if accepted else 'recusada'}: {f.out['resolution'][:300]}"},
                dedupe_key=f"dispute-resolved:{did}")
        audit(cur, me_["agency_id"], me_["id"], "dispute:resolve", "disputes", did, after=out)
    return jsonify(to_json(out))


@api.get("/my/statement")
@require_role("caregiver")
def my_statement():
    """Extrato do cuidador: itens dos últimos 90 dias e pagamentos."""
    me_ = current()
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute(ITEM_SELECT + "WHERE pi.caregiver_id = %s AND pi.status <> 'void' "
                    "AND pi.created_at > now() - interval '90 days' ORDER BY sh.starts_at DESC", (me_["id"],))
        items = cur.fetchall()
        cur.execute("SELECT py.id, py.net_cents, py.gross_cents, py.method, py.status, py.paid_at, py.receipt_url, "
                    "pp.starts_on, pp.ends_on FROM payouts py JOIN pay_periods pp ON pp.id = py.pay_period_id "
                    "WHERE py.caregiver_id = %s ORDER BY py.id DESC LIMIT 24", (me_["id"],))
        payouts = cur.fetchall()
    totals: dict[str, int] = {}
    for it in items:
        totals[it["status"]] = totals.get(it["status"], 0) + it["total_cents"]
    return jsonify(to_json({"items": items, "payouts": payouts, "totals": totals}))
