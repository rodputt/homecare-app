"""Cobrança das famílias: horas realizadas de cada idoso num período viram uma fatura, e a fatura vira
uma cobrança no Asaas (Pix, boleto ou cartão, à escolha da família).

Fluxo: prévia (quanto cada família deve no período) -> rascunho (fatura com os plantões) -> emitir
(cria a cobrança no Asaas e manda o link pelo WhatsApp) -> paga (webhook do Asaas, ou baixa manual).
Sem ASAAS_API_KEY a emissão é manual: a fatura fica pendente e o admin dá baixa quando a família pagar.

Horas realizadas = check-in até check-out dos plantões concluídos (completed, approved, paid).
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from . import asaas
from .audit import audit
from .http import ApiError
from .messages import enqueue
from .payroll import brl
from .shifts import agency_tz, local_midnight

DONE = ("completed", "approved", "paid")
PAID_STATUSES = {"RECEIVED", "CONFIRMED", "RECEIVED_IN_CASH", "DUNNING_RECEIVED"}
EVENT_STATUS = {
    "PAYMENT_RECEIVED": "paid", "PAYMENT_CONFIRMED": "paid", "PAYMENT_OVERDUE": "overdue",
    "PAYMENT_REFUNDED": "refunded", "PAYMENT_DELETED": "cancelled", "PAYMENT_RESTORED": "pending",
    "PAYMENT_RECEIVED_IN_CASH_UNDONE": "pending",
}


def digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def valid_cpf_cnpj(value: str | None) -> bool:
    d = digits(value)
    if len(d) == 11 and len(set(d)) > 1:
        for n in (9, 10):
            s = sum(int(d[i]) * (n + 1 - i) for i in range(n))
            if (s * 10 % 11) % 10 != int(d[n]):
                return False
        return True
    if len(d) == 14 and len(set(d)) > 1:
        for n in (12, 13):
            w = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2][13 - n:]
            s = sum(int(d[i]) * w[i] for i in range(n))
            r = s % 11
            if (0 if r < 2 else 11 - r) != int(d[n]):
                return False
        return True
    return False


def _billable(cur: Any, agency_id: int, starts_on: date, ends_on: date, patient_id: int | None = None) -> list[dict]:
    """Plantões concluídos no período, ainda fora de qualquer fatura, com os minutos realizados."""
    tz = agency_tz(cur, agency_id)
    lo, hi = local_midnight(starts_on, tz), local_midnight(ends_on + timedelta(days=1), tz)
    sql = ("SELECT s.id AS shift_id, s.patient_id, s.starts_at, s.ends_at, s.purpose, "
           "GREATEST(0, round(extract(epoch FROM a.check_out_at - a.check_in_at) / 60))::int AS minutes "
           "FROM shifts s JOIN attendances a ON a.shift_id = s.id "
           "WHERE s.agency_id = %s AND s.status = ANY(%s) AND s.starts_at >= %s AND s.starts_at < %s "
           "AND a.check_in_at IS NOT NULL AND a.check_out_at IS NOT NULL "
           "AND NOT EXISTS (SELECT 1 FROM invoice_items ii WHERE ii.shift_id = s.id AND ii.active)")
    params: list[Any] = [agency_id, list(DONE), lo, hi]
    if patient_id is not None:
        sql += " AND s.patient_id = %s"
        params.append(patient_id)
    cur.execute(sql + " ORDER BY s.starts_at", params)
    return cur.fetchall()


def _payer(cur: Any, patient_id: int) -> dict | None:
    cur.execute("SELECT * FROM patient_contacts WHERE patient_id = %s AND is_payer", (patient_id,))
    return cur.fetchone()


def payer_problem(payer: dict | None) -> str | None:
    if payer is None:
        return "sem responsável pagador"
    if not valid_cpf_cnpj(payer.get("cpf_cnpj")):
        return "pagador sem CPF/CNPJ válido"
    return None


def price(patient: dict, shifts: list[dict]) -> dict:
    """Quanto cobrar: por visita quando o cliente tem preço por visita (limpeza), senão por hora realizada.
    Visita de companhia (motivo preenchido) vale o valor por hora de companhia."""
    from .companion import hourly_cents as companion_cents
    minutes = sum(s["minutes"] for s in shifts)
    visit = patient.get("billing_visit_cents")
    if visit:
        return {"minutes": minutes, "visits": len(shifts), "visit_cents": visit, "hourly_cents": None,
                "amount_cents": len(shifts) * visit, "per_shift": lambda s: visit}
    rate = patient.get("billing_hourly_cents")
    companion = companion_cents(patient)

    def per_shift(s: dict) -> int:
        return round(s["minutes"] * ((companion if s.get("purpose") else rate) or 0) / 60)

    return {"minutes": minutes, "visits": None, "visit_cents": None, "hourly_cents": rate,
            "amount_cents": sum(per_shift(s) for s in shifts), "per_shift": per_shift}


def no_price_problem(patient: dict, shifts: list[dict] | None = None) -> str | None:
    if patient.get("billing_visit_cents") or patient.get("billing_hourly_cents"):
        return None
    if shifts and all(s.get("purpose") for s in shifts):
        return None  # só companhia: vale o valor por hora de companhia
    return "sem valor por visita" if patient.get("service_line") == "cleaning" else "sem valor por hora"


def preview(cur: Any, agency_id: int, starts_on: date, ends_on: date, line: str | None = None) -> list[dict]:
    """O que cada família deve no período: plantões ainda não faturados x valor/hora do idoso."""
    cur.execute("SELECT id, name, billing_hourly_cents, billing_visit_cents, billing_companion_cents, service_line, status "
                "FROM patients WHERE agency_id = %s AND (%s::text IS NULL OR service_line = %s) "
                "ORDER BY name", (agency_id, line, line))
    patients = cur.fetchall()
    by_patient: dict[int, list[dict]] = {}
    for s in _billable(cur, agency_id, starts_on, ends_on):
        by_patient.setdefault(s["patient_id"], []).append(s)
    out = []
    for p in patients:
        shifts = by_patient.get(p["id"], [])
        cur.execute("SELECT * FROM invoices WHERE patient_id = %s AND starts_on = %s AND ends_on = %s "
                    "AND status <> 'cancelled'", (p["id"], starts_on, ends_on))
        existing = cur.fetchone()
        if not shifts and not existing:
            continue
        pr = price(p, shifts)
        payer = _payer(cur, p["id"])
        out.append({
            "patient_id": p["id"], "patient_name": p["name"], "service_line": p["service_line"],
            "shifts": len(shifts), "minutes": pr["minutes"],
            "hourly_cents": pr["hourly_cents"], "visit_cents": pr["visit_cents"], "amount_cents": pr["amount_cents"],
            "payer_name": payer and payer["name"], "problem": no_price_problem(p, shifts) or payer_problem(payer),
            "invoice": existing,
        })
    return out


def create_draft(cur: Any, agency_id: int, patient_id: int, starts_on: date, ends_on: date, due_date: date,
                 actor: dict) -> dict:
    cur.execute("SELECT * FROM patients WHERE id = %s AND agency_id = %s FOR UPDATE", (patient_id, agency_id))
    patient = cur.fetchone()
    if patient is None:
        raise ApiError(404, "idoso não encontrado")
    from .lines import guard_line
    guard_line(patient["service_line"], "cliente")
    shifts = _billable(cur, agency_id, starts_on, ends_on, patient_id)
    if no_price_problem(patient, shifts):
        what = "por visita" if patient["service_line"] == "cleaning" else "por hora"
        raise ApiError(422, f"{patient['name']}: defina o valor {what} cobrado do cliente")
    if not shifts:
        raise ApiError(409, f"{patient['name']}: nenhum plantão realizado e ainda não cobrado no período")
    pr = price(patient, shifts)
    minutes, amount = pr["minutes"], pr["amount_cents"]
    if amount <= 0:
        raise ApiError(409, "valor zero: confira os horários de check-in e check-out")
    payer = _payer(cur, patient_id)
    cur.execute("SELECT 1 FROM invoices WHERE patient_id = %s AND starts_on = %s AND ends_on = %s "
                "AND status <> 'cancelled'", (patient_id, starts_on, ends_on))
    if cur.fetchone():
        raise ApiError(409, f"{patient['name']}: já existe fatura neste período")
    cur.execute(
        "INSERT INTO invoices (agency_id, patient_id, payer_contact_id, starts_on, ends_on, minutes, hourly_cents, "
        "visits, visit_cents, amount_cents, due_date, created_by) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
        (agency_id, patient_id, payer and payer["id"], starts_on, ends_on, minutes, pr["hourly_cents"] or 0,
         pr["visits"], pr["visit_cents"], amount, due_date, actor["id"]))
    inv = cur.fetchone()
    for s in shifts:
        cur.execute("INSERT INTO invoice_items (invoice_id, shift_id, minutes, amount_cents) VALUES (%s, %s, %s, %s)",
                    (inv["id"], s["shift_id"], s["minutes"], pr["per_shift"](s)))
    audit(cur, agency_id, actor["id"], "invoice:create", "invoices", inv["id"], after=inv)
    return inv


def get_invoice(cur: Any, agency_id: int, invoice_id: int, *, lock: bool = False) -> dict:
    cur.execute("SELECT i.*, p.name AS patient_name, p.service_line, c.name AS payer_name, c.phone AS payer_phone "
                "FROM invoices i JOIN patients p ON p.id = i.patient_id "
                "LEFT JOIN patient_contacts c ON c.id = i.payer_contact_id "
                "WHERE i.id = %s AND i.agency_id = %s" + (" FOR UPDATE OF i" if lock else ""), (invoice_id, agency_id))
    row = cur.fetchone()
    if row is None:
        raise ApiError(404, "fatura não encontrada")
    from .lines import guard_line
    guard_line(row["service_line"], "fatura")
    return row


def items(cur: Any, invoice_id: int) -> list[dict]:
    cur.execute("SELECT ii.shift_id, ii.minutes, ii.amount_cents, s.starts_at, s.ends_at, u.name AS caregiver_name "
                "FROM invoice_items ii JOIN shifts s ON s.id = ii.shift_id LEFT JOIN users u ON u.id = s.caregiver_id "
                "WHERE ii.invoice_id = %s ORDER BY s.starts_at", (invoice_id,))
    return cur.fetchall()


def notify_family(cur: Any, inv: dict) -> None:
    """Manda o link da fatura ao pagador pelo WhatsApp (na janela de 24h ou como template aprovado)."""
    if not inv.get("payer_phone"):
        return
    cur.execute("SELECT name FROM agencies WHERE id = %s", (inv["agency_id"],))
    agency = cur.fetchone()["name"]
    link = inv.get("invoice_url") or "o portal da família"
    service = (f"{inv['visits']} {'visita' if inv['visits'] == 1 else 'visitas'} de limpeza" if inv.get("visits")
               else f"{inv['minutes'] / 60:.1f}h de cuidado")
    text = (f"Olá! A fatura de {inv['patient_name']} na {agency} está disponível: {brl(inv['amount_cents'])}, "
            f"{service}, vencimento {inv['due_date'].strftime('%d/%m/%Y')}.\n"
            f"Pague por Pix, boleto ou cartão: {link}").replace(".0h", "h")
    enqueue(cur, phone=inv["payer_phone"], kind="invoice", agency_id=inv["agency_id"],
            params={"text": text, "patient": inv["patient_name"], "amount": brl(inv["amount_cents"]),
                    "due": inv["due_date"].strftime("%d/%m/%Y"), "link": link},
            dedupe_key=f"invoice:{inv['id']}:issued")


def apply_payment_event(cur: Any, event: str, payment: dict) -> dict | None:
    """Webhook do Asaas: atualiza a fatura pelo id da cobrança (ou pelo externalReference)."""
    pid = str(payment.get("id", ""))
    cur.execute("SELECT * FROM invoices WHERE provider_id = %s FOR UPDATE", (pid,))
    inv = cur.fetchone()
    ref = str(payment.get("externalReference") or "")
    if inv is None and ref.startswith("invoice:") and ref[8:].isdigit():
        cur.execute("SELECT * FROM invoices WHERE id = %s FOR UPDATE", (int(ref[8:]),))
        inv = cur.fetchone()
    if inv is None:
        return None
    status = EVENT_STATUS.get(event)
    if status is None and str(payment.get("status")) in PAID_STATUSES:
        status = "paid"
    if status is None:
        cur.execute("UPDATE invoices SET provider_status = %s WHERE id = %s", (payment.get("status"), inv["id"]))
        return inv
    if inv["status"] == "paid" and status in ("overdue", "pending"):
        return inv  # evento atrasado não desfaz um pagamento
    net = payment.get("netValue")
    cur.execute(
        "UPDATE invoices SET status = %s, provider_id = coalesce(provider_id, %s), provider_status = %s, "
        "billing_type = coalesce(%s, billing_type), net_cents = coalesce(%s, net_cents), "
        "paid_at = CASE WHEN %s = 'paid' THEN coalesce(paid_at, now()) ELSE paid_at END WHERE id = %s RETURNING *",
        (status, pid or None, payment.get("status"), payment.get("billingType"),
         round(float(net) * 100) if net is not None else None, status, inv["id"]))
    new = cur.fetchone()
    if status == "cancelled":  # cancelada: os plantões podem entrar numa fatura nova
        cur.execute("UPDATE invoice_items SET active = false WHERE invoice_id = %s", (inv["id"],))
    audit(cur, inv["agency_id"], None, f"invoice:{status}", "invoices", inv["id"], after={"event": event})
    return new
