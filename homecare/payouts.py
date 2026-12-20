"""Aprovação, fechamento do período e repasse aos cuidadores.

Fluxo: plantão concluído gera item (pending) -> coordenação aprova (approved; plantão vira approved)
-> admin fecha o período (itens aprovados entram nele) -> exporta para o contador -> informa o líquido
da folha de cada pessoa (payout) -> envia o Pix pelo Asaas ou paga por fora e registra a referência
-> pagamento confirmado: itens e plantões viram paid e o cuidador recebe aviso no WhatsApp.

Só o admin mexe em dinheiro. Toda etapa vai para a auditoria.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from . import asaas
from .audit import audit
from .lines import cats_for, guard_line, line_of_user, staff_line
from .http import ApiError
from .messages import enqueue
from .payroll import brl, compute
from .shifts import agency_tz, local_midnight, transition


def approve_items(cur: Any, agency_id: int, ids: list[int], actor: dict) -> int:
    cur.execute("SELECT pi.*, sh.status AS shift_status FROM pay_items pi LEFT JOIN shifts sh ON sh.id = pi.shift_id "
                "WHERE pi.agency_id = %s AND pi.id = ANY(%s) AND pi.caregiver_id IN (SELECT user_id FROM caregivers WHERE category = ANY(%s)) FOR UPDATE OF pi",
                (agency_id, ids, cats_for(staff_line())))
    rows = cur.fetchall()
    if len(rows) != len(set(ids)):
        raise ApiError(404, "item não encontrado")
    n = 0
    for it in rows:
        if it["status"] != "pending":
            continue
        cur.execute("UPDATE pay_items SET status = 'approved', approved_by = %s, approved_at = now() WHERE id = %s",
                    (actor["id"], it["id"]))
        if it["shift_id"] and it["shift_status"] == "completed":
            cur.execute("SELECT * FROM shifts WHERE id = %s FOR UPDATE", (it["shift_id"],))
            transition(cur, cur.fetchone(), "approved", actor["id"])
        audit(cur, agency_id, actor["id"], "pay_item:approve", "pay_items", it["id"])
        n += 1
    return n


def adjust_item(cur: Any, item: dict, minutes: int, reason: str, actor: dict) -> dict:
    """Correção nunca apaga: o item antigo vira void e um novo item o substitui (corrects_item_id)."""
    if item["status"] in ("paid", "void") or item["payout_id"]:
        raise ApiError(409, "item já pago, anulado ou em pagamento: não pode ser corrigido")
    cur.execute("SELECT employment_type, hourly_rate_cents FROM caregivers WHERE user_id = %s", (item["caregiver_id"],))
    cg = cur.fetchone()
    cur.execute("SELECT settings FROM agencies WHERE id = %s", (item["agency_id"],))
    divisor = float((cur.fetchone()["settings"] or {}).get("dsr_divisor", 6))
    b = compute(minutes, cg["hourly_rate_cents"], cg["employment_type"], divisor)
    cur.execute("UPDATE pay_items SET status = 'void' WHERE id = %s", (item["id"],))
    cur.execute(
        "INSERT INTO pay_items (agency_id, shift_id, caregiver_id, minutes, base_cents, vacation_cents, "
        "vacation_bonus_cents, thirteenth_cents, dsr_cents, total_cents, corrects_item_id, adjust_reason) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
        (item["agency_id"], item["shift_id"], item["caregiver_id"], b.minutes, b.base_cents, b.vacation_cents,
         b.vacation_bonus_cents, b.thirteenth_cents, b.dsr_cents, b.total_cents, item["id"], reason))
    new = cur.fetchone()
    audit(cur, item["agency_id"], actor["id"], "pay_item:adjust", "pay_items", item["id"],
          before={"minutes": item["minutes"], "total_cents": item["total_cents"]},
          after={"new_item": new["id"], "minutes": minutes, "total_cents": new["total_cents"], "reason": reason})
    return new


def close_period(cur: Any, period: dict, actor: dict) -> dict:
    if period["status"] != "open":
        raise ApiError(409, "período já fechado")
    tz = agency_tz(cur, period["agency_id"])
    lo = local_midnight(period["starts_on"], tz)
    hi = local_midnight(period["ends_on"] + timedelta(days=1), tz)
    # Cada central fecha só a própria equipe: o período de limpeza leva só os itens das diaristas.
    cats = cats_for(period["service_line"])
    cur.execute("UPDATE pay_items pi SET pay_period_id = %s FROM shifts sh WHERE sh.id = pi.shift_id "
                "AND pi.agency_id = %s AND pi.status = 'approved' AND pi.pay_period_id IS NULL "
                "AND sh.starts_at >= %s AND sh.starts_at < %s AND sh.required_category = ANY(%s)",
                (period["id"], period["agency_id"], lo, hi, cats))
    included = cur.rowcount
    cur.execute("SELECT count(*) AS n FROM pay_items pi JOIN shifts sh ON sh.id = pi.shift_id "
                "WHERE pi.agency_id = %s AND pi.status IN ('pending', 'disputed') AND sh.starts_at >= %s "
                "AND sh.starts_at < %s AND sh.required_category = ANY(%s)", (period["agency_id"], lo, hi, cats))
    left_out = cur.fetchone()["n"]
    cur.execute("UPDATE pay_periods SET status = 'closed', closed_at = now() WHERE id = %s RETURNING *", (period["id"],))
    closed = cur.fetchone()
    audit(cur, period["agency_id"], actor["id"], "pay_period:close", "pay_periods", period["id"],
          after={"items": included, "left_out": left_out})
    return {"period": closed, "items_included": included, "items_left_out": left_out}


def period_summary(cur: Any, period_id: int) -> list[dict]:
    cur.execute(
        "SELECT pi.caregiver_id, u.name, c.cpf, c.employment_type, c.pix_key_type, (c.pix_key IS NOT NULL) AS has_pix, "
        "count(*) AS items, sum(pi.minutes) AS minutes, sum(pi.base_cents) AS base_cents, "
        "sum(pi.vacation_cents) AS vacation_cents, sum(pi.vacation_bonus_cents) AS vacation_bonus_cents, "
        "sum(pi.thirteenth_cents) AS thirteenth_cents, sum(pi.dsr_cents) AS dsr_cents, sum(pi.total_cents) AS total_cents "
        "FROM pay_items pi JOIN caregivers c ON c.user_id = pi.caregiver_id JOIN users u ON u.id = pi.caregiver_id "
        "WHERE pi.pay_period_id = %s AND pi.status <> 'void' GROUP BY pi.caregiver_id, u.name, c.cpf, "
        "c.employment_type, c.pix_key_type, c.pix_key ORDER BY u.name", (period_id,))
    rows = cur.fetchall()
    for r in rows:
        for k in ("minutes", "base_cents", "vacation_cents", "vacation_bonus_cents", "thirteenth_cents",
                  "dsr_cents", "total_cents"):
            r[k] = int(r[k] or 0)
    return rows


def create_payouts(cur: Any, period: dict, entries: list[dict], actor: dict) -> list[dict]:
    if period["status"] != "closed":
        raise ApiError(409, "feche o período antes de criar os pagamentos")
    gross = {r["caregiver_id"]: r for r in period_summary(cur, period["id"])}
    out = []
    for e in entries:
        cid, net = e["caregiver_id"], e["net_cents"]
        if cid not in gross:
            raise ApiError(422, f"cuidador {cid} não tem itens neste período")
        cur.execute("SELECT pix_key, pix_key_type FROM caregivers WHERE user_id = %s", (cid,))
        cg = cur.fetchone()
        method = e.get("method") or ("asaas" if asaas.configured() and cg["pix_key"] else "manual")
        if method == "asaas" and not cg["pix_key"]:
            raise ApiError(422, f"{gross[cid]['name']} não tem chave Pix cadastrada")
        cur.execute("SELECT 1 FROM payouts WHERE pay_period_id = %s AND caregiver_id = %s "
                    "AND status NOT IN ('failed', 'cancelled')", (period["id"], cid))
        if cur.fetchone():
            raise ApiError(409, f"já existe pagamento para {gross[cid]['name']} neste período")
        cur.execute("INSERT INTO payouts (agency_id, pay_period_id, caregiver_id, gross_cents, net_cents, method, "
                    "pix_key, pix_key_type, created_by) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
                    (period["agency_id"], period["id"], cid, gross[cid]["total_cents"], net, method,
                     cg["pix_key"], cg["pix_key_type"], actor["id"]))
        p = cur.fetchone()
        cur.execute("UPDATE pay_items SET payout_id = %s WHERE pay_period_id = %s AND caregiver_id = %s "
                    "AND status = 'approved' AND payout_id IS NULL", (p["id"], period["id"], cid))
        audit(cur, period["agency_id"], actor["id"], "payout:create", "payouts", p["id"],
              after={"caregiver_id": cid, "gross_cents": p["gross_cents"], "net_cents": net, "method": method})
        out.append(p)
    return out


def get_payout(cur: Any, agency_id: int, payout_id: int) -> dict:
    cur.execute("SELECT * FROM payouts WHERE id = %s AND agency_id = %s FOR UPDATE", (payout_id, agency_id))
    p = cur.fetchone()
    if p is None:
        raise ApiError(404, "pagamento não encontrado")
    cur.execute("SELECT service_line FROM pay_periods WHERE id = %s", (p["pay_period_id"],))
    guard_line(cur.fetchone()["service_line"], "pagamento")
    return p


def finalize(cur: Any, payout: dict, actor_id: int | None) -> None:
    """Pagamento confirmado: itens e plantões viram pagos e o cuidador recebe o aviso."""
    cur.execute("UPDATE payouts SET status = 'done', paid_at = coalesce(paid_at, now()) WHERE id = %s", (payout["id"],))
    cur.execute("UPDATE pay_items SET status = 'paid', paid_at = now(), payment_ref = %s WHERE payout_id = %s "
                "AND status = 'approved' RETURNING shift_id", (payout["provider_id"] or payout["reference"], payout["id"]))
    for r in cur.fetchall():
        if r["shift_id"]:
            cur.execute("SELECT * FROM shifts WHERE id = %s FOR UPDATE", (r["shift_id"],))
            sh = cur.fetchone()
            if sh["status"] == "approved":
                transition(cur, sh, "paid", actor_id)
    cur.execute("SELECT u.phone, pp.starts_on, pp.ends_on FROM users u, pay_periods pp "
                "WHERE u.id = %s AND pp.id = %s", (payout["caregiver_id"], payout["pay_period_id"]))
    r = cur.fetchone()
    how = "por Pix" if payout["method"] == "asaas" else "pela empresa"
    text = (f"Pagamento de {brl(payout['net_cents'])} referente a {_d(r['starts_on'])} a {_d(r['ends_on'])} "
            f"enviado {how}.")
    enqueue(cur, phone=r["phone"], kind="pay_update", params={"text": text}, agency_id=payout["agency_id"],
            user_id=payout["caregiver_id"], dedupe_key=f"payout:{payout['id']}")
    audit(cur, payout["agency_id"], actor_id, "payout:done", "payouts", payout["id"])


def _d(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def fail(cur: Any, payout: dict, error: str, actor_id: int | None) -> None:
    """Falhou: libera os itens para um novo pagamento."""
    cur.execute("UPDATE payouts SET status = 'failed', error = %s WHERE id = %s", (error[:300], payout["id"]))
    cur.execute("UPDATE pay_items SET payout_id = NULL WHERE payout_id = %s AND status = 'approved'", (payout["id"],))
    audit(cur, payout["agency_id"], actor_id, "payout:failed", "payouts", payout["id"], after={"error": error[:300]})


def apply_provider_status(cur: Any, provider_id: str, status: str, *, receipt_url: str | None = None,
                          fail_reason: str | None = None) -> None:
    cur.execute("SELECT * FROM payouts WHERE provider_id = %s FOR UPDATE", (provider_id,))
    p = cur.fetchone()
    if p is None or p["status"] in ("done", "failed", "cancelled"):
        return
    cur.execute("UPDATE payouts SET provider_status = %s, receipt_url = coalesce(%s, receipt_url) WHERE id = %s",
                (status[:30], receipt_url, p["id"]))
    mapped = asaas.STATUS_MAP.get(status)
    if mapped == "done":
        finalize(cur, p, None)
    elif mapped == "failed":
        fail(cur, p, fail_reason or f"Asaas: {status}", None)
        from .messages import notify_staff
        notify_staff(cur, p["agency_id"], f"Pix do pagamento {p['id']} falhou: {fail_reason or status}. "
                     "Confira a chave Pix e envie de novo.", f"payout-failed:{p['id']}", roles=("admin",),
                     line=line_of_user(cur, p["caregiver_id"]))
