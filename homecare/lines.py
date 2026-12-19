"""Linhas de serviço: cuidado (Eça Home Care) e limpeza (Eça Cleaner) no mesmo motor.

A linha mora no cliente (patients.service_line) e na categoria do profissional (scheduling.LINE_OF).
Tudo o que muda entre as duas é texto, cor e regra de escala; agenda, convocação, check-in,
cobrança e repasse são os mesmos.

O vocabulário da limpeza troca "plantão" por "visita" e "idoso" por "cliente" nas mensagens que
vão para a diarista (WhatsApp) e nas respostas da API que ela e o cliente leem.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from .http import ApiError
from .scheduling import LINE_OF

LABEL = {"care": "Cuidado", "cleaning": "Limpeza"}
BRAND = {"care": "Eça Home Care", "cleaning": "Eça Cleaner"}

# Ordem importa: expressões com artigo antes da palavra solta.
_CLEANING_WORDS: list[tuple[str, str]] = [
    (r"\bSeus próximos plantões\b", "Suas próximas visitas"),
    (r"\bBom plantão\b", "Boa visita"),
    (r"\b([Ss])eu plantão\b", lambda m: ("S" if m.group(1) == "S" else "s") + "ua visita"),
    (r"\b([Ee])ste plantão\b", lambda m: ("E" if m.group(1) == "E" else "e") + "sta visita"),
    (r"\bprontuário do plantão\b", "registro da visita"),
    (r"\bConvocação de plantão\b", "Convocação de visita"),
    (r"\bo início do plantão\b", "o início da visita"),
    (r"\bum plantão\b", "uma visita"),
    (r"\bdo plantão\b", "da visita"),
    (r"\bno plantão\b", "na visita"),
    (r"\bao plantão\b", "à visita"),
    (r"\bo plantão\b", "a visita"),
    (r"\bO plantão\b", "A visita"),
    (r"\bplantões\b", "visitas"),
    (r"\bPlantões\b", "Visitas"),
    (r"\bplantão\b", "visita"),
    (r"\bPlantão\b", "Visita"),
    (r"\bdo idoso\b", "do cliente"),
    (r"\bo idoso\b", "o cliente"),
    (r"\bidosos\b", "clientes"),
    (r"\bidoso\b", "cliente"),
    (r"\bequipe de cuidado\b", "equipe de limpeza"),
]
_COMPILED = [(re.compile(p), r) for p, r in _CLEANING_WORDS]


def speak(text: str, line: str | None) -> str:
    """Texto com o vocabulário da linha. Cuidado (ou linha desconhecida) volta igual."""
    if line != "cleaning" or not text:
        return text
    for pattern, repl in _COMPILED:
        text = pattern.sub(repl, text)
    return text


def line_of_category(category: str | None) -> str:
    return LINE_OF.get(category or "", "care")


def check_line(patient: dict, categories: Iterable[str]) -> None:
    """Uma casa de limpeza só recebe diarista; uma casa de cuidado nunca recebe diarista."""
    line = patient.get("service_line") or "care"
    wrong = sorted({c for c in categories if LINE_OF.get(c) != line})
    if wrong:
        if line == "cleaning":
            raise ApiError(422, "este cliente é de limpeza: as visitas são sempre de diarista")
        raise ApiError(422, "diarista só atende clientes de limpeza; escolha cuidador, técnico ou enfermeiro")


def line_of_phone(cur: Any, phone: str | None) -> str:
    """Linha de quem recebe a mensagem: diarista recebe no vocabulário da limpeza; cliente de limpeza também."""
    if not phone:
        return "care"
    cur.execute("SELECT c.category FROM users u JOIN caregivers c ON c.user_id = u.id WHERE u.phone = %s", (phone,))
    row = cur.fetchone()
    if row:
        return line_of_category(row["category"])
    cur.execute("SELECT p.service_line FROM patient_contacts pc JOIN patients p ON p.id = pc.patient_id "
                "WHERE pc.phone = %s ORDER BY pc.id LIMIT 1", (phone,))
    row = cur.fetchone()
    return (row and row["service_line"]) or "care"
