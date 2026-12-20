"""Catálogo das mensagens de WhatsApp e fila de saída (wa_outbox).

Cada tipo tem duas formas:
- dentro da janela de 24h depois da última mensagem da pessoa: texto livre com botões interativos;
- fora da janela: template aprovado pela Meta (nome e parâmetros abaixo; ver docs/whatsapp-templates.md).
Tipos sem template só saem dentro da janela.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

WEEKDAYS = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")
CATEGORY_LABEL = {"cuidador": "cuidador(a)", "tecnico_enfermagem": "técnico(a) de enfermagem",
                  "enfermeiro": "enfermeiro(a)", "diarista": "diarista"}


def when(dt: datetime, tz: ZoneInfo) -> str:
    d = dt.astimezone(tz)
    return f"{WEEKDAYS[d.isoweekday() - 1]} {d:%d/%m} às {d:%H:%M}"


def hhmm(dt: datetime, tz: ZoneInfo) -> str:
    return dt.astimezone(tz).strftime("%H:%M")


@dataclass(frozen=True)
class Kind:
    render: Callable[[dict], dict]          # -> {"text": ..., "buttons": [(id, título)] | None, "rows": ...}
    template: str | None = None             # nome do template aprovado na Meta
    template_params: tuple[str, ...] = ()   # chaves de params, na ordem das variáveis do template
    template_buttons: Callable[[dict], list[str]] | None = None  # payloads dos botões de resposta rápida


def _offer(p: dict) -> dict:
    text = (f"Convocação de plantão ({p['category']}):\n{p['patient']}, {p['area']}\n{p['when']} até {p['end']}\n"
            f"Responda até {p['deadline']}. Sem resposta, a convocação conta como recusa.")
    return {"text": text, "buttons": [(f"offer:accept:{p['offer_id']}", "Aceitar"),
                                      (f"offer:decline:{p['offer_id']}", "Recusar")]}


KINDS: dict[str, Kind] = {
    "text": Kind(lambda p: {"text": p["text"], "buttons": p.get("buttons"), "rows": p.get("rows")}),
    "invite": Kind(
        lambda p: {"text": f"Olá, {p['name']}! A {p['agency']} convidou você para a equipe de cuidado.\n"
                           f"Leia o contrato e o termo de privacidade: {p['link']}\n"
                           "Se concordar, toque em Aceito.",
                   "buttons": [("terms:accept", "Aceito"), ("terms:help", "Tenho dúvidas")]},
        template="convite_cuidador", template_params=("name", "agency", "link"),
        template_buttons=lambda p: ["terms:accept", "terms:help"]),
    "login_code": Kind(
        lambda p: {"text": f"Seu código de acesso é {p['code']}. Ele vale 10 minutos. Não compartilhe."},
        template="codigo_acesso", template_params=("code",)),
    "offer": Kind(_offer, template="convocacao_plantao",
                  template_params=("category", "patient", "area", "when", "end", "deadline"),
                  template_buttons=lambda p: [f"offer:accept:{p['offer_id']}", f"offer:decline:{p['offer_id']}"]),
    "reminder": Kind(
        lambda p: {"text": f"Lembrete: plantão com {p['patient']} {p['when']} ({p['address']}).",
                   "buttons": [(f"confirm:{p['shift_id']}", "Confirmo"), (f"cantgo:{p['shift_id']}", "Não vou conseguir")]},
        template="lembrete_plantao", template_params=("patient", "when", "address"),
        template_buttons=lambda p: [f"confirm:{p['shift_id']}", f"cantgo:{p['shift_id']}"]),
    "no_checkin": Kind(
        lambda p: {"text": f"Seu plantão com {p['patient']} começou às {p['start']} e ainda não tem check-in.",
                   "buttons": [(f"checkin:{p['shift_id']}", "Cheguei"), (f"late:{p['shift_id']}", "Vou atrasar")]},
        template="plantao_sem_checkin", template_params=("patient", "start"),
        template_buttons=lambda p: [f"checkin:{p['shift_id']}", f"late:{p['shift_id']}"]),
    "staff_alert": Kind(
        lambda p: {"text": p["text"]},
        template="alerta_coordenacao", template_params=("text",)),
    "family_summary": Kind(
        lambda p: {"text": p["text"]},
        template="resumo_dia", template_params=("patient", "text")),
    "invoice": Kind(
        lambda p: {"text": p["text"]},
        template="fatura_disponivel", template_params=("patient", "amount", "due", "link")),
    "pay_update": Kind(
        lambda p: {"text": p["text"], "buttons": [("extrato", "Ver extrato")]},
        template="atualizacao_pagamento", template_params=("text",), template_buttons=lambda p: ["extrato"]),
}


def render(kind: str, params: dict) -> dict:
    """Mensagem pronta para enviar, no vocabulário da linha de quem recebe (limpeza fala "visita")."""
    from .lines import speak
    out = dict(KINDS[kind].render(params))
    out["text"] = speak(out.get("text") or "", params.get("line"))
    return out


def enqueue(cur: Any, *, phone: str | None, kind: str, params: dict, agency_id: int | None = None,
            user_id: int | None = None, dedupe_key: str | None = None, shift_id: int | None = None,
            offer_id: int | None = None, not_before: datetime | None = None) -> int | None:
    """Põe uma mensagem na fila. Sem telefone, não faz nada. dedupe_key repetida é ignorada."""
    if not phone:
        return None
    if kind not in KINDS:
        raise ValueError(kind)
    if "line" not in params:
        from .lines import line_of_phone
        if line_of_phone(cur, phone) == "cleaning":
            params = {**params, "line": "cleaning"}
    cur.execute(
        "INSERT INTO wa_outbox (agency_id, user_id, phone, kind, params, dedupe_key, shift_id, offer_id, not_before) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, coalesce(%s, now())) "
        "ON CONFLICT (dedupe_key) DO NOTHING RETURNING id",
        (agency_id, user_id, phone, kind, Jsonb(params), dedupe_key, shift_id, offer_id, not_before))
    row = cur.fetchone()
    if row and not not_before:
        from .whatsapp import wake_worker
        wake_worker(cur)
    return row["id"] if row else None


def notify_staff(cur: Any, agency_id: int, text: str, dedupe_key: str, *, roles: tuple[str, ...] = ("admin", "coordinator"),
                 line: str | None = None) -> int:
    """Alerta para a equipe. Com `line`, só a central daquela linha recebe (e quem vê as duas, o dono)."""
    cur.execute("SELECT id, phone FROM users WHERE agency_id = %s AND role = ANY(%s) AND status = 'active' "
                "AND phone IS NOT NULL AND (%s::text IS NULL OR service_line IS NULL OR service_line = %s)",
                (agency_id, list(roles), line, line))
    n = 0
    for u in cur.fetchall():
        if enqueue(cur, phone=u["phone"], kind="staff_alert", params={"text": text}, agency_id=agency_id,
                   user_id=u["id"], dedupe_key=f"{dedupe_key}:u{u['id']}"):
            n += 1
    return n


def offer_params(cur: Any, offer_id: int, tz: ZoneInfo) -> dict:
    cur.execute(
        "SELECT o.id, o.expires_at, sh.starts_at, sh.ends_at, sh.required_category, sh.purpose, p.name, p.address "
        "FROM shift_offers o JOIN shifts sh ON sh.id = o.shift_id JOIN patients p ON p.id = sh.patient_id "
        "WHERE o.id = %s", (offer_id,))
    r = cur.fetchone()
    # Só o bairro/cidade (depois da última vírgula) na convocação; o endereço completo vai no lembrete.
    area = (r["address"] or "").split(",")[-1].strip() or "endereço no app"
    category = CATEGORY_LABEL[r["required_category"]]
    if r["purpose"]:  # visita de companhia: "companhia: levar à consulta"
        from .companion import PURPOSE_TASK
        category = f"companhia: {PURPOSE_TASK[r['purpose']]}"
    return {"offer_id": r["id"], "category": category, "patient": r["name"],
            "area": area, "when": when(r["starts_at"], tz), "end": hhmm(r["ends_at"], tz),
            "deadline": when(r["expires_at"], tz) if r["expires_at"] else "o início do plantão"}


def in_window(last_inbound: datetime | None, now: datetime) -> bool:
    return last_inbound is not None and now - last_inbound < timedelta(hours=23, minutes=50)
