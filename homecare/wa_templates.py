"""Modelos de mensagem (templates) do WhatsApp, definidos no código e cadastrados pela API da Meta.

Fora da janela de 24 horas depois da última mensagem da pessoa, o WhatsApp só entrega templates
aprovados. Os nomes e a ordem das variáveis seguem `messages.KINDS` (template / template_params).
O texto é neutro entre as linhas (cuidado e limpeza): fala em "atendimento", não em "plantão".

Uso (Heroku: More > Run console):
    python -m homecare.wa_templates          # mostra o status de cada modelo na Meta
    python -m homecare.wa_templates --sync   # cadastra os que faltam

Precisa de WA_TOKEN (token permanente do usuário do sistema) e WA_WABA_ID (conta do WhatsApp Business).
"""
from __future__ import annotations

import re
import sys
from typing import Any

from .messages import KINDS

LANG = "pt_BR"


def _qr(*labels: str) -> dict:
    return {"type": "BUTTONS", "buttons": [{"type": "QUICK_REPLY", "text": t} for t in labels]}


def _body(text: str, *examples: str) -> dict:
    comp: dict[str, Any] = {"type": "BODY", "text": text}
    if examples:
        comp["example"] = {"body_text": [list(examples)]}
    return comp


TEMPLATES: dict[str, dict] = {
    "codigo_acesso": {
        "category": "AUTHENTICATION",
        "components": [
            {"type": "BODY", "add_security_recommendation": True},
            {"type": "FOOTER", "code_expiration_minutes": 10},
            {"type": "BUTTONS", "buttons": [{"type": "OTP", "otp_type": "COPY_CODE", "text": "Copiar código"}]},
        ],
    },
    "convite_cuidador": {
        "category": "UTILITY",
        "components": [
            _body("Olá, {{1}}! A {{2}} convidou você para fazer parte da equipe. Leia o contrato e o termo de "
                  "privacidade neste link: {{3}} . Se concordar, toque em Aceito.",
                  "Ana", "Eça", "https://somoseca.com/convite/exemplo"),
            _qr("Aceito", "Tenho dúvidas"),
        ],
    },
    "convocacao_plantao": {
        "category": "UTILITY",
        "components": [
            _body("Nova convocação de atendimento ({{1}}): {{2}}, na região {{3}}. Começa {{4}} e vai até {{5}}. "
                  "Responda até {{6}}; sem resposta, a convocação conta como recusa.",
                  "Cuidador(a)", "Dona Lúcia", "Pinheiros", "seg 20/12 às 08:00", "20:00", "hoje às 18:00"),
            _qr("Aceitar", "Recusar"),
        ],
    },
    "lembrete_plantao": {
        "category": "UTILITY",
        "components": [
            _body("Lembrete do seu atendimento com {{1}}: {{2}}, no endereço {{3}}. Você confirma?",
                  "Dona Lúcia", "amanhã às 08:00", "Rua Eça, 100"),
            _qr("Confirmo", "Não vou conseguir"),
        ],
    },
    "plantao_sem_checkin": {
        "category": "UTILITY",
        "components": [
            _body("Seu atendimento com {{1}} começou às {{2}} e ainda não tem check-in. Já chegou?",
                  "Dona Lúcia", "08:00"),
            _qr("Cheguei", "Vou atrasar"),
        ],
    },
    "alerta_coordenacao": {
        "category": "UTILITY",
        "components": [
            _body("Alerta da operação da Eça: {{1}}. Veja os detalhes no painel.",
                  "o atendimento de Dona Lúcia ainda não tem check-in"),
        ],
    },
    "resumo_dia": {
        "category": "UTILITY",
        "components": [
            _body("Resumo do dia de {{1}}: {{2}}. Qualquer dúvida, responda esta mensagem.",
                  "Dona Lúcia", "almoçou bem, tomou os remédios e caminhou 20 minutos"),
        ],
    },
    "fatura_disponivel": {
        "category": "UTILITY",
        "components": [
            _body("A fatura dos atendimentos de {{1}} está disponível: {{2}}, com vencimento em {{3}}. "
                  "Pague por Pix, boleto ou cartão neste link: {{4}} . Obrigado!",
                  "Dona Lúcia", "R$ 2.823,33", "26/12/2026", "https://somoseca.com/familia"),
        ],
    },
    "atualizacao_pagamento": {
        "category": "UTILITY",
        "components": [
            _body("Atualização do seu pagamento na Eça: {{1}}. Toque abaixo para ver o extrato.",
                  "o repasse de R$ 50,00 foi enviado por Pix"),
            _qr("Ver extrato"),
        ],
    },
}


def variables(template: dict) -> int:
    body = next((c for c in template["components"] if c["type"] == "BODY"), {})
    return len(set(re.findall(r"\{\{(\d+)\}\}", body.get("text", ""))))


def payload(name: str) -> dict:
    t = TEMPLATES[name]
    return {"name": name, "language": LANG, "category": t["category"], "components": t["components"]}


def remote_status(api: Any, base: str, headers: dict) -> dict[str, str]:
    url = f"{base}/message_templates?fields=name,status,language&limit=200"
    data = api("GET", url, headers=headers)
    return {t["name"]: t.get("status", "?") for t in data.get("data", []) if t.get("language") == LANG}


def sync(create: bool = False) -> dict[str, str]:
    """Status de cada modelo na Meta; com create=True cadastra os que faltam."""
    from .whatsapp import _api, cfg
    token, waba = cfg("WA_TOKEN"), cfg("WA_WABA_ID")
    if not token or not waba:
        raise SystemExit("faltam WA_TOKEN e/ou WA_WABA_ID")
    version = cfg("WA_GRAPH_VERSION", "v23.0")
    base = f"https://graph.facebook.com/{version}/{waba}"
    headers = {"Authorization": "Bearer " + token}
    status = remote_status(_api, base, headers)
    out: dict[str, str] = {}
    for name in TEMPLATES:
        if name in status:
            out[name] = status[name]
        elif create:
            try:
                res = _api("POST", f"{base}/message_templates", headers=headers, json=payload(name))
                out[name] = "criado: " + str(res.get("status", "PENDING"))
            except RuntimeError as exc:
                out[name] = "erro: " + str(exc)
        else:
            out[name] = "falta cadastrar"
    return out


def main(argv: list[str]) -> None:
    from app import app
    with app.app_context():
        for name, st in sync(create="--sync" in argv).items():
            print(f"{name:24} {st}")


if __name__ == "__main__":
    main(sys.argv[1:])


# Garantia: todo template usado em messages.KINDS está definido aqui, com o mesmo número de variáveis.
for _kind in KINDS.values():
    if _kind.template and _kind.template != "codigo_acesso":
        assert variables(TEMPLATES[_kind.template]) == len(_kind.template_params), _kind.template
