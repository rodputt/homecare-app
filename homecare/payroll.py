"""Valores a pagar por plantão realizado.

Contrato intermitente (CLT art. 452-A, § 6º): ao fim de cada período de prestação de serviço, o
empregado recebe a remuneração, as férias proporcionais com acréscimo de um terço, o 13º proporcional
e o repouso semanal remunerado. O app calcula esses valores por plantão para o admin conferir e pagar;
INSS, FGTS e IRRF são da folha do contador, e o pagamento ao cuidador é o líquido da folha.

DSR: por padrão 1/6 da remuneração (um dia de descanso a cada seis trabalhados). O contador pode
trocar o divisor em agencies.settings.dsr_divisor.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .audit import audit


@dataclass(frozen=True)
class PayBreakdown:
    minutes: int
    base_cents: int
    vacation_cents: int
    vacation_bonus_cents: int
    thirteenth_cents: int
    dsr_cents: int

    @property
    def total_cents(self) -> int:
        return (self.base_cents + self.vacation_cents + self.vacation_bonus_cents + self.thirteenth_cents
                + self.dsr_cents)


def compute(minutes: int, hourly_rate_cents: int | None, employment_type: str,
            dsr_divisor: float = 6.0) -> PayBreakdown:
    base = round(minutes * (hourly_rate_cents or 0) / 60)
    if employment_type != "clt_intermitente":
        # CLT mensalista: salário e encargos vêm da folha. Autônomo: só o valor do serviço.
        return PayBreakdown(minutes, base, 0, 0, 0, 0)
    vacation = round(base / 12)
    return PayBreakdown(minutes, base, vacation, round(vacation / 3), round(base / 12),
                        round(base / dsr_divisor) if dsr_divisor else 0)


def _dsr_divisor(cur: Any, agency_id: int) -> float:
    cur.execute("SELECT settings FROM agencies WHERE id = %s", (agency_id,))
    row = cur.fetchone()
    try:
        return float((row["settings"] or {}).get("dsr_divisor", 6))
    except (TypeError, ValueError):
        return 6.0


def create_pay_item(cur: Any, shift: dict) -> dict | None:
    """Cria o item a pagar de um plantão concluído. Idempotente: um item vigente por plantão."""
    cur.execute("SELECT id FROM pay_items WHERE shift_id = %s AND status <> 'void' AND corrects_item_id IS NULL",
                (shift["id"],))
    if cur.fetchone():
        return None
    cur.execute("SELECT employment_type, hourly_rate_cents FROM caregivers WHERE user_id = %s",
                (shift["caregiver_id"],))
    cg = cur.fetchone()
    minutes = int((shift["ends_at"] - shift["starts_at"]).total_seconds() // 60)
    b = compute(minutes, cg["hourly_rate_cents"], cg["employment_type"], _dsr_divisor(cur, shift["agency_id"]))
    cur.execute(
        "INSERT INTO pay_items (agency_id, shift_id, caregiver_id, minutes, base_cents, vacation_cents, "
        "vacation_bonus_cents, thirteenth_cents, dsr_cents, total_cents) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *",
        (shift["agency_id"], shift["id"], shift["caregiver_id"], b.minutes, b.base_cents, b.vacation_cents,
         b.vacation_bonus_cents, b.thirteenth_cents, b.dsr_cents, b.total_cents))
    item = cur.fetchone()
    audit(cur, shift["agency_id"], None, "pay_item:create", "pay_items", item["id"], after=item)
    return item


def brl(cents: int) -> str:
    s = f"{abs(cents) / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-R$ " if cents < 0 else "R$ ") + s
