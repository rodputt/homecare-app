"""Dona Claudia com inteligência: um modelo Claude lê a mensagem (texto ou áudio transcrito), decide quais
ferramentas usar (agenda, check-in, nota, ocorrência, tarefas, extrato, avisar a coordenação...) e responde
em linguagem natural. Quando nenhuma ferramenta se aplica, ela conversa e interpreta o que a pessoa quis dizer.

O menu e os botões continuam: botão, localização, foto e comando exato de uma palavra (AGENDA, CHEGUEI...)
seguem pelo caminho fixo do bot.py, que é instantâneo e não custa nada. Só texto livre e áudio vêm para cá.

Liga sozinho quando existe ANTHROPIC_API_KEY (CLAUDIA_LLM=off desliga). Se a API falhar, o bot volta ao menu.
Variáveis: CLAUDIA_MODEL (padrão claude-opus-5-5), CLAUDIA_EFFORT (padrão low), CLAUDIA_MAX_PER_DAY
(padrão 80 mensagens por número por dia; acima disso volta ao menu), CLAUDIA_DRY_RUN=1 (sem API, para testes).

Cada ferramenta roda as mesmas funções do bot e do app, na mesma transação, com as mesmas regras de
permissão: a cuidadora só mexe nos próprios plantões; a família só vê o idoso de quem é contato.
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from psycopg.types.json import Jsonb

from .http import ApiError
from .messages import CATEGORY_LABEL, enqueue, hhmm, notify_staff, when

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"
MAX_STEPS = 6
HISTORY_WINDOW = timedelta(hours=12)
HISTORY_TURNS = 12


class ClaudiaUnavailable(RuntimeError):
    """A camada de LLM não respondeu: o bot usa o caminho fixo (menu)."""


def enabled() -> bool:
    from .play_review import active
    if active():
        return False
    if os.environ.get("CLAUDIA_LLM", "").lower() == "off":
        return False
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDIA_DRY_RUN") == "1")


# --------------------------------------------------------------------------- cliente (trocável nos testes)

_client: Any = None


def client() -> Any:
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic(timeout=float(os.environ.get("CLAUDIA_TIMEOUT_S", "45")), max_retries=1)
    return _client


def set_client(c: Any) -> None:
    """Testes: injeta um cliente falso com .beta.messages.create(**kw)."""
    global _client
    _client = c


def _create(**kw: Any) -> Any:
    model = os.environ.get("CLAUDIA_MODEL", DEFAULT_MODEL)
    extra: dict[str, Any] = {}
    if "haiku" not in model:  # Haiku não tem fallback do lado do servidor
        extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    return client().beta.messages.create(
        model=model, max_tokens=4000,
        output_config={"effort": os.environ.get("CLAUDIA_EFFORT", "low")},
        cache_control={"type": "ephemeral"}, **extra, **kw)


# --------------------------------------------------------------------------- persona

PERSONA = """Você é a Dona Claudia, a assistente de WhatsApp da Eça, empresa brasileira de cuidado de idosos em casa (Eça Home Care) e de limpeza residencial (Eça Cleaner). O nome homenageia a avó do fundador: você é acolhedora, calma, respeitosa e prática, como uma avó que também é ótima coordenadora. A assinatura da marca é "A casa continua sua."

Como você responde:
- Português do Brasil, simples e caloroso, sem exagero. É WhatsApp: em geral 1 a 4 frases curtas. Nada de títulos ou markdown com #; pode usar *negrito* com moderação e listas com "•".
- Use as ferramentas para consultar e para registrar. Nunca invente horário, nome, valor, tarefa ou registro: se não veio de uma ferramenta, você não sabe.
- Entenda a intenção mesmo com erro de digitação, gíria ou áudio transcrito. A transcrição de áudio pode trocar palavras: se algo crítico (nome, horário, remédio, dose) estiver ambíguo, pergunte antes de registrar.
- Uma mensagem pode pedir várias coisas (ex.: "cheguei e já dei o café"): faça todas, na ordem certa.
- Quando nenhuma ferramenta serve, converse e ajude com bom senso. Se for algo que a coordenação precisa saber ou decidir (folga, troca, reclamação, elogio, dúvida de pagamento, problema na casa, saúde), use a ferramenta de avisar a coordenação e diga que ela vai responder.
- Emergência (queda com ferimento, falta de ar, dor no peito, desmaio, confusão súbita, sangramento): diga para ligar 192 (SAMU) agora, e registre/avise com urgência. Você não dá diagnóstico, não muda remédio nem dose: orientação clínica é da enfermagem e da coordenação.
- Privacidade: fale só do que é da própria pessoa. Nunca passe telefone, endereço, salário ou dados de outra pessoa ou de outro idoso.
- Não prometa o que não depende de você (aprovar folga, mudar valor, trocar profissional): a coordenação decide.
- Nota ou ocorrência: escreva o texto fiel ao que a pessoa disse, claro e objetivo, sem acrescentar fatos.
- Depois de usar ferramentas, responda com um resumo curto do que foi feito e do que falta.
- Se a pessoa só cumprimentar, cumprimente pelo primeiro nome e pergunte como pode ajudar."""

ROLE_TEXT = {
    "caregiver": """Você está falando com uma profissional da equipe (cuidador(a), técnico(a) de enfermagem, enfermeiro(a) ou diarista). Ela usa você para ver a agenda, responder convocações, fazer check-in e check-out, marcar tarefas, registrar notas e ocorrências, ver o extrato e falar com a coordenação.
- Check-in só vale perto do horário do plantão; se a ferramenta recusar, explique o motivo que ela deu.
- Para registrar algo do plantão (o idoso comeu, dormiu, tomou banho, está agitado), use registrar_nota. Para algo fora do normal (queda, recusa de remédio, febre, machucado, briga, falta de material importante), use registrar_ocorrencia; urgente=true quando há risco à saúde agora.
- Se ela disser que fez tarefas do plano, consulte ver_tarefas e marque as que batem com o que ela disse.
- Se ela não puder ir a um plantão, use pedir_para_faltar: a ferramenta manda botões para ela confirmar; não diga que já foi cancelado.
- Lembre que localização se envia pelo clipe > Localização, e fotos podem ir direto na conversa durante o plantão.
- Com diarista (linha de limpeza) diga "visita" no lugar de "plantão" e "cliente" no lugar de "idoso".""",
    "family": """Você está falando com um familiar ou responsável por um cliente da Eça. A pessoa quer saber se tem alguém em casa, como foi o dia, quem vem e quando, e as faturas. Ela pode pedir coisas e reclamar.
- Use ver_dia_de_hoje, ver_proximos_atendimentos e ver_faturas para responder; fale só do(s) idoso(s) de quem ela é contato.
- Sobre ocorrências, diga apenas que a equipe registrou e a coordenação foi avisada; detalhes clínicos são com a coordenação.
- Todo pedido, mudança, reclamação, elogio ou preocupação de saúde vai para a coordenação com avisar_coordenacao. Em emergência, oriente ligar 192 (SAMU) e avise com urgente=true.
- Fale com carinho e segurança: a família confia a casa e alguém querido à Eça.""",
    "staff": """Você está falando com alguém da coordenação/administração da Eça. Ajude com um retrato rápido da operação: buracos de escala, plantões de hoje (quem está em casa, quem não fez check-in) e ocorrências recentes. Para mudar escala, pagar ou cadastrar, indique o painel em somoseca.com.""",
}


# --------------------------------------------------------------------------- contexto das ferramentas

class Turn:
    """Uma mensagem em atendimento: guarda o que as ferramentas quiseram mandar (botões, listas)."""

    def __init__(self, ctx: Any, role: str, contact: dict | None = None):
        self.ctx, self.cur, self.role, self.contact = ctx, ctx.cur, role, contact
        self.buttons: list[tuple[str, str]] | None = None
        self.rows: list[tuple[str, str]] | None = None
        self.n = 0
        self.tools_used: list[str] = []

    def key(self, name: str) -> str:
        self.n += 1
        return f"claudia:{self.ctx.inbox_id}:{name}:{self.n}"


class Capture:
    """Ctx que guarda as respostas em vez de mandar: as funções do bot viram ferramentas sem mudar nada nelas."""

    def __init__(self, ctx: Any, turn: Turn):
        self.cur, self.phone, self.user, self.inbox_id, self.tz = ctx.cur, ctx.phone, ctx.user, ctx.inbox_id, ctx.tz
        self.turn = turn
        self.texts: list[str] = []

    def reply(self, text: str, buttons: list | None = None, rows: list | None = None, dedupe_key: str | None = None) -> None:
        self.texts.append(text)
        if buttons:
            self.turn.buttons, self.turn.rows = list(buttons), None
        if rows:
            self.turn.rows, self.turn.buttons = list(rows), None


def _run_bot(turn: Turn, fn: Callable[..., Any], *args: Any) -> str:
    cap = Capture(turn.ctx, turn)
    fn(cap, *args)
    return "\n".join(cap.texts) or "feito"


def _schema(props: dict | None = None, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props or {}, "required": required or [], "additionalProperties": False}


def tool(name: str, description: str, props: dict | None = None, required: list[str] | None = None) -> dict:
    return {"name": name, "description": description, "input_schema": _schema(props, required), "strict": True}


TEXT = {"type": "string"}
FLAG = {"type": "boolean"}


# --------------------------------------------------------------------------- ferramentas da equipe de campo

def _bot() -> Any:
    from . import bot
    return bot


def _next_shift(turn: Turn, within: timedelta = timedelta(hours=36)) -> dict | None:
    now = datetime.now(timezone.utc)
    turn.cur.execute("SELECT * FROM shifts WHERE caregiver_id = %s AND status IN ('confirmed', 'offered', 'in_progress') "
                     "AND ends_at > %s AND starts_at < %s ORDER BY starts_at LIMIT 1 FOR UPDATE",
                     (turn.ctx.user["id"], now, now + within))
    return turn.cur.fetchone()


def t_agenda(turn: Turn, _: dict) -> str:
    return _run_bot(turn, _bot()._agenda)


def t_offers(turn: Turn, _: dict) -> str:
    cur, tz = turn.cur, turn.ctx.tz
    cur.execute("SELECT o.id, o.expires_at, sh.starts_at, sh.ends_at, p.name FROM shift_offers o "
                "JOIN shifts sh ON sh.id = o.shift_id JOIN patients p ON p.id = sh.patient_id "
                "WHERE o.caregiver_id = %s AND o.response = 'pending' AND sh.status = 'offered' "
                "ORDER BY sh.starts_at LIMIT 10", (turn.ctx.user["id"],))
    rows = cur.fetchall()
    if not rows:
        return "Nenhuma convocação esperando resposta."
    return "Convocações esperando resposta:\n" + "\n".join(
        f"• convocacao_id={r['id']}: {r['name']}, {when(r['starts_at'], tz)} até {hhmm(r['ends_at'], tz)}"
        + (f" (responder até {when(r['expires_at'], tz)})" if r["expires_at"] else "") for r in rows)


def t_answer_offer(turn: Turn, inp: dict) -> str:
    return _run_bot(turn, _bot()._offer, int(inp["convocacao_id"]), bool(inp["aceitar"]))


def t_check_in(turn: Turn, _: dict) -> str:
    return _run_bot(turn, _bot()._check_in, None)


def t_check_out(turn: Turn, _: dict) -> str:
    return _run_bot(turn, _bot()._check_out)


def t_tasks(turn: Turn, _: dict) -> str:
    from . import care
    shift = _bot()._in_progress(turn.ctx)
    if shift is None:
        return "Sem plantão em andamento: as tarefas aparecem depois do check-in."
    tasks = care.shift_tasks(turn.cur, shift)
    if not tasks:
        return "Este plantão não tem tarefas cadastradas."
    return "Tarefas do plantão:\n" + "\n".join(
        f"• tarefa_id={t['id']}: {t['title']}" + (f" (por volta das {t['suggested_time']})" if t["suggested_time"] else "")
        + (" [obrigatória]" if t["required"] else "") + (" — FEITA" if t["done_at"] else " — pendente") for t in tasks)


def t_mark_tasks(turn: Turn, inp: dict) -> str:
    from . import care
    shift = _bot()._in_progress(turn.ctx)
    if shift is None:
        raise ApiError(409, "tarefas só durante o plantão, depois do check-in")
    done, failed = [], []
    titles = {t["id"]: t["title"] for t in care.shift_tasks(turn.cur, shift)}
    for tid in inp["tarefa_ids"][:20]:
        try:
            care.complete_task(turn.cur, shift, int(tid), turn.ctx.user)
            done.append(titles.get(int(tid), str(tid)))
        except ApiError as exc:
            failed.append(f"{tid}: {exc.message}")
    pending = [t["title"] for t in care.shift_tasks(turn.cur, shift) if not t["done_at"]]
    return (f"Marcadas como feitas: {', '.join(done) or 'nenhuma'}." + (f" Falharam: {'; '.join(failed)}." if failed else "")
            + (f" Ainda pendentes: {', '.join(pending)}." if pending else " Todas as tarefas estão feitas."))


def t_note(turn: Turn, inp: dict) -> str:
    return _run_bot(turn, _bot()._note, str(inp["texto"])[:2000])


def t_incident(turn: Turn, inp: dict) -> str:
    from . import care
    bot = _bot()
    shift = bot._in_progress(turn.ctx) or bot._recent_completed(turn.ctx)
    text = str(inp["descricao"])[:2000]
    if shift is None:
        notify_staff(turn.cur, turn.ctx.user["agency_id"], f"{'URGENTE: ' if inp['urgente'] else ''}"
                     f"{turn.ctx.user['name']} relatou pelo WhatsApp (fora de plantão): {text[:600]}", turn.key("inc"))
        return "Não há plantão em andamento, então não virou ocorrência do plantão; a coordenação foi avisada com o relato."
    care.add_incident(turn.cur, shift, turn.ctx.user, severity="high" if inp["urgente"] else "medium", description=text)
    return "Ocorrência registrada no plantão e a coordenação foi avisada" + (
        " com prioridade ALTA (a família responsável também)." if inp["urgente"] else ".")


def t_extrato(turn: Turn, _: dict) -> str:
    return _run_bot(turn, _bot()._extrato)


def t_late(turn: Turn, inp: dict) -> str:
    shift = _next_shift(turn, timedelta(hours=12))
    if shift is None:
        return "Não achei plantão nas próximas 12 horas."
    cur, tz = turn.cur, turn.ctx.tz
    cur.execute("SELECT name FROM patients WHERE id = %s", (shift["patient_id"],))
    patient = cur.fetchone()["name"]
    extra = str(inp.get("detalhe") or "").strip()[:300]
    notify_staff(cur, turn.ctx.user["agency_id"], f"{turn.ctx.user['name']} avisou que vai atrasar para o plantão com "
                 f"{patient} ({when(shift['starts_at'], tz)})" + (f": {extra}" if extra else "."), turn.key("late"))
    return f"Coordenação avisada do atraso no plantão com {patient} ({when(shift['starts_at'], tz)})."


def t_cant_go(turn: Turn, _: dict) -> str:
    shift = _next_shift(turn)
    if shift is None or shift["status"] == "in_progress":
        return "Não achei plantão futuro nas próximas 36 horas para desmarcar."
    turn.cur.execute("SELECT name FROM patients WHERE id = %s", (shift["patient_id"],))
    patient = turn.cur.fetchone()["name"]
    turn.buttons = [(f"cantgo:{shift['id']}", "Confirmo, não vou"), (f"confirm:{shift['id']}", "Vou sim")]
    turn.rows = None
    return (f"Mandei botões para ela confirmar que não vai ao plantão com {patient} {when(shift['starts_at'], turn.ctx.tz)}. "
            "Só depois do toque em 'Confirmo, não vou' o plantão é liberado e a coordenação avisada.")


def t_tell_staff(turn: Turn, inp: dict) -> str:
    who = turn.ctx.user["name"] if turn.ctx.user else (turn.contact or {}).get("name", "alguém")
    if turn.role == "family" and turn.contact:
        who = f"{turn.contact['name']} (família de {turn.contact['patient']}, {turn.ctx.phone})"
    elif turn.ctx.user:
        who = f"{who} ({turn.ctx.phone})"
    agency = turn.ctx.user["agency_id"] if turn.ctx.user else turn.contact["agency_id"]
    text = f"{'URGENTE: ' if inp['urgente'] else ''}Recado de {who} pela Dona Claudia: {str(inp['mensagem'])[:800]}"
    n = notify_staff(turn.cur, agency, text, turn.key("staff"))
    return "Coordenação avisada." if n else "Recado guardado, mas nenhum coordenador tem WhatsApp cadastrado agora."


# --------------------------------------------------------------------------- ferramentas da família

def _family_patients(turn: Turn) -> list[dict]:
    turn.cur.execute("SELECT DISTINCT p.id, p.name, p.agency_id FROM patient_contacts c JOIN patients p ON p.id = c.patient_id "
                     "WHERE c.phone = %s AND p.status <> 'discharged' ORDER BY p.name", (turn.ctx.phone,))
    return turn.cur.fetchall()


def t_family_day(turn: Turn, _: dict) -> str:
    from .api.family import _day
    from .shifts import agency_tz
    out = []
    for p in _family_patients(turn):
        tz = agency_tz(turn.cur, p["agency_id"])
        d = _day(turn.cur, p, tz, datetime.now(tz))
        lines = [f"{p['name']}:"]
        if d["here"]:
            lines.append(f"• Em casa agora: {d['here']['caregiver_name']} (chegou às {hhmm(d['here']['check_in_at'], tz)}, "
                         f"até {hhmm(d['here']['ends_at'], tz)})" if d["here"]["check_in_at"] else
                         f"• Plantão em andamento com {d['here']['caregiver_name']}")
        else:
            lines.append("• Ninguém da equipe em casa agora.")
        for e in d["events"][-15:]:
            lines.append(f"• {hhmm(e['at'], tz)} {e['kind']}: {str(e['text'])[:300]}")
        if d["next"]:
            lines.append(f"• Próximo: {when(d['next']['starts_at'], tz)}"
                         + (f" com {d['next']['caregiver_name'].split()[0]}" if d["next"]["caregiver_name"] else " (profissional a definir)"))
        out.append("\n".join(lines))
    return "\n\n".join(out) or "Nenhum cliente ativo ligado a este número."


def t_family_next(turn: Turn, _: dict) -> str:
    from .shifts import agency_tz
    now = datetime.now(timezone.utc)
    out = []
    for p in _family_patients(turn):
        tz = agency_tz(turn.cur, p["agency_id"])
        turn.cur.execute("SELECT sh.starts_at, sh.ends_at, u.name AS who FROM shifts sh LEFT JOIN users u ON u.id = sh.caregiver_id "
                         "WHERE sh.patient_id = %s AND sh.status IN ('open', 'offered', 'confirmed', 'in_progress') "
                         "AND sh.ends_at > %s AND sh.starts_at < %s ORDER BY sh.starts_at LIMIT 14",
                         (p["id"], now, now + timedelta(days=7)))
        rows = turn.cur.fetchall()
        out.append(f"{p['name']}:\n" + ("\n".join(
            f"• {when(r['starts_at'], tz)}–{hhmm(r['ends_at'], tz)} " + (r["who"].split()[0] if r["who"] else "(a definir)")
            for r in rows) or "• Nada agendado nos próximos 7 dias."))
    return "\n\n".join(out) or "Nenhum cliente ativo ligado a este número."


def t_family_invoices(turn: Turn, _: dict) -> str:
    from .payroll import brl
    ids = [p["id"] for p in _family_patients(turn)]
    turn.cur.execute("SELECT p.name, i.amount_cents, i.due_date, i.status, i.invoice_url FROM invoices i "
                     "JOIN patients p ON p.id = i.patient_id WHERE i.patient_id = ANY(%s) "
                     "AND i.status IN ('pending', 'overdue', 'paid') ORDER BY i.due_date DESC LIMIT 6", (ids,))
    rows = turn.cur.fetchall()
    if not rows:
        return "Nenhuma fatura emitida."
    label = {"pending": "a pagar", "overdue": "VENCIDA", "paid": "paga"}
    return "\n".join(f"• {r['name']}: {brl(r['amount_cents'])}, vence {r['due_date']:%d/%m/%Y}, {label[r['status']]}"
                     + (f", link: {r['invoice_url']}" if r["invoice_url"] and r["status"] != "paid" else "") for r in rows)


# --------------------------------------------------------------------------- ferramentas da coordenação

def t_staff_gaps(turn: Turn, _: dict) -> str:
    cap = Capture(turn.ctx, turn)
    _bot()._staff(cap, {"text": "buracos"}, "")
    return "\n".join(cap.texts)


def t_staff_today(turn: Turn, _: dict) -> str:
    from .shifts import local_midnight
    tz = turn.ctx.tz
    today = datetime.now(tz).date()
    turn.cur.execute(
        "SELECT sh.starts_at, sh.ends_at, sh.status, p.name AS patient, u.name AS who, a.check_in_at FROM shifts sh "
        "JOIN patients p ON p.id = sh.patient_id LEFT JOIN users u ON u.id = sh.caregiver_id "
        "LEFT JOIN attendances a ON a.shift_id = sh.id WHERE sh.agency_id = %s AND sh.status <> 'cancelled' "
        "AND sh.starts_at < %s AND sh.ends_at > %s ORDER BY sh.starts_at LIMIT 40",
        (turn.ctx.user["agency_id"], local_midnight(today + timedelta(days=1), tz), local_midnight(today, tz)))
    rows = turn.cur.fetchall()
    now = datetime.now(timezone.utc)
    lines = []
    for r in rows:
        flag = ""
        if r["status"] in ("confirmed", "offered") and r["starts_at"] < now and not r["check_in_at"]:
            flag = " ⚠ sem check-in"
        lines.append(f"• {hhmm(r['starts_at'], tz)}–{hhmm(r['ends_at'], tz)} {r['patient']}: "
                     f"{(r['who'] or 'sem profissional')} [{r['status']}]{flag}")
    return "Plantões de hoje:\n" + "\n".join(lines) if lines else "Nenhum plantão hoje."


def t_staff_incidents(turn: Turn, _: dict) -> str:
    turn.cur.execute("SELECT i.created_at, i.severity, i.description, p.name AS patient, u.name AS who FROM incidents i "
                     "JOIN shifts sh ON sh.id = i.shift_id JOIN patients p ON p.id = sh.patient_id "
                     "LEFT JOIN users u ON u.id = i.reported_by WHERE sh.agency_id = %s AND i.created_at > now() - interval '48 hours' "
                     "ORDER BY i.created_at DESC LIMIT 15", (turn.ctx.user["agency_id"],))
    rows = turn.cur.fetchall()
    return "\n".join(f"• {when(r['created_at'], turn.ctx.tz)} {r['patient']} ({r['severity']}, por {r['who']}): "
                     f"{r['description'][:200]}" for r in rows) or "Nenhuma ocorrência nas últimas 48h."


# --------------------------------------------------------------------------- catálogo

TELL_STAFF = tool("avisar_coordenacao", "Manda um recado para a coordenação da Eça pelo WhatsApp. Use para pedidos, "
                  "folgas, trocas, reclamações, elogios, dúvidas de pagamento, preocupações de saúde e qualquer coisa que "
                  "precise de uma pessoa.", {"mensagem": TEXT, "urgente": FLAG}, ["mensagem", "urgente"])

TOOLS: dict[str, list[tuple[dict, Callable[[Turn, dict], str]]]] = {
    "caregiver": [
        (tool("ver_agenda", "Plantões/visitas da profissional nos próximos 7 dias."), t_agenda),
        (tool("ver_convocacoes", "Convocações de plantão esperando resposta, com convocacao_id."), t_offers),
        (tool("responder_convocacao", "Aceita ou recusa uma convocação. Só use quando a pessoa disser claramente.",
              {"convocacao_id": {"type": "integer"}, "aceitar": FLAG}, ["convocacao_id", "aceitar"]), t_answer_offer),
        (tool("fazer_checkin", "Registra a chegada (check-in) no plantão de agora."), t_check_in),
        (tool("fazer_checkout", "Registra a saída (check-out) do plantão em andamento."), t_check_out),
        (tool("ver_tarefas", "Tarefas do plano de cuidado do plantão em andamento, com tarefa_id e se já foram feitas."), t_tasks),
        (tool("marcar_tarefas_feitas", "Marca tarefas do plantão em andamento como feitas.",
              {"tarefa_ids": {"type": "array", "items": {"type": "integer"}}}, ["tarefa_ids"]), t_mark_tasks),
        (tool("registrar_nota", "Registra uma nota no prontuário do plantão (como o idoso está, o que comeu, humor...).",
              {"texto": TEXT}, ["texto"]), t_note),
        (tool("registrar_ocorrencia", "Registra uma ocorrência (algo fora do normal) e avisa a coordenação na hora.",
              {"descricao": TEXT, "urgente": FLAG}, ["descricao", "urgente"]), t_incident),
        (tool("ver_extrato", "Resumo do mês: plantões realizados e valores (a aprovar, aprovado, pago)."), t_extrato),
        (tool("avisar_atraso", "Avisa a coordenação que vai atrasar para o próximo plantão.",
              {"detalhe": TEXT}, ["detalhe"]), t_late),
        (tool("pedir_para_faltar", "A pessoa não vai conseguir ir ao próximo plantão: manda botões para ela confirmar."),
         t_cant_go),
        (TELL_STAFF, t_tell_staff),
    ],
    "family": [
        (tool("ver_dia_de_hoje", "Como está o dia do(s) idoso(s) deste contato: quem está em casa, chegadas, tarefas, notas e próximo atendimento."),
         t_family_day),
        (tool("ver_proximos_atendimentos", "Atendimentos agendados dos próximos 7 dias, com o primeiro nome do profissional."),
         t_family_next),
        (tool("ver_faturas", "Faturas recentes: valor, vencimento, situação e link de pagamento."), t_family_invoices),
        (TELL_STAFF, t_tell_staff),
    ],
    "staff": [
        (tool("ver_buracos", "Plantões sem profissional confirmado nas próximas 48h."), t_staff_gaps),
        (tool("ver_plantoes_de_hoje", "Todos os plantões de hoje, com quem está e quem não fez check-in."), t_staff_today),
        (tool("ver_ocorrencias_recentes", "Ocorrências registradas nas últimas 48h."), t_staff_incidents),
    ],
}


# --------------------------------------------------------------------------- memória curta da conversa

def _history(cur: Any, phone: str) -> list[dict]:
    cur.execute("SELECT role, content FROM wa_chat WHERE phone = %s AND created_at > %s ORDER BY id DESC LIMIT %s",
                (phone, datetime.now(timezone.utc) - HISTORY_WINDOW, HISTORY_TURNS))
    rows = list(reversed(cur.fetchall()))
    msgs: list[dict] = []
    for r in rows:
        if msgs and msgs[-1]["role"] == r["role"]:
            msgs[-1]["content"] += "\n" + r["content"]
        else:
            msgs.append({"role": r["role"], "content": r["content"]})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    if msgs and msgs[-1]["role"] == "user":  # pergunta que ficou sem resposta (erro): junta com a nova
        msgs.pop()
    return msgs


def _remember(cur: Any, phone: str, role: str, content: str, meta: dict | None = None) -> None:
    cur.execute("INSERT INTO wa_chat (phone, role, content, meta) VALUES (%s, %s, %s, %s)",
                (phone, role, content[:4000], Jsonb(meta or {})))


def _over_limit(cur: Any, phone: str) -> bool:
    limit = int(os.environ.get("CLAUDIA_MAX_PER_DAY", "80"))
    cur.execute("SELECT count(*) AS n FROM wa_chat WHERE phone = %s AND role = 'user' AND created_at > now() - interval '1 day'",
                (phone,))
    return cur.fetchone()["n"] >= limit


def _situation(turn: Turn) -> str:
    ctx, cur = turn.ctx, turn.cur
    tz = ctx.tz
    if tz is None:
        from .shifts import agency_tz
        tz = agency_tz(cur, turn.contact["agency_id"])
    now = datetime.now(timezone.utc)
    parts = [f"Agora: {when(now, tz)} (horário local da empresa)."]
    if turn.role == "family":
        pats = ", ".join(p["name"] for p in _family_patients(turn))
        parts.append(f"Você fala com {turn.contact['name']}" + (f" ({turn.contact['relation']})" if turn.contact.get("relation") else "")
                     + f", contato de: {pats or turn.contact['patient']}.")
        return "\n".join(parts)
    user = ctx.user
    if turn.role == "staff":
        parts.append(f"Você fala com {user['name']}, da coordenação ({user['role']}).")
        return "\n".join(parts)
    cur.execute("SELECT category FROM caregivers WHERE user_id = %s", (user["id"],))
    row = cur.fetchone()
    cat = row["category"] if row else "cuidador"
    parts.append(f"Você fala com {user['name']}, {CATEGORY_LABEL.get(cat, cat)}"
                 + (" (linha de limpeza: use visita/cliente)." if cat == "diarista" else "."))
    cur.execute("SELECT sh.starts_at, sh.ends_at, sh.status, p.name FROM shifts sh JOIN patients p ON p.id = sh.patient_id "
                "WHERE sh.caregiver_id = %s AND sh.status IN ('in_progress', 'confirmed', 'offered') AND sh.ends_at > %s "
                "ORDER BY (sh.status = 'in_progress') DESC, sh.starts_at LIMIT 1", (user["id"], now))
    sh = cur.fetchone()
    if sh and sh["status"] == "in_progress":
        parts.append(f"Plantão em andamento com {sh['name']} até {hhmm(sh['ends_at'], tz)}.")
    elif sh:
        parts.append(f"Próximo plantão: {sh['name']}, {when(sh['starts_at'], tz)}–{hhmm(sh['ends_at'], tz)}"
                     + (" (convocação ainda sem resposta)." if sh["status"] == "offered" else "."))
    else:
        parts.append("Sem plantão agendado.")
    return "\n".join(parts)


# --------------------------------------------------------------------------- atendimento

def respond(ctx: Any, text: str, *, role: str, contact: dict | None = None, audio: bool = False) -> None:
    """Responde uma mensagem livre com o modelo. Levanta ClaudiaUnavailable se não der (o bot usa o menu).

    Roda dentro da transação da mensagem: se uma ferramenta falhar no meio, o erro volta para o modelo
    (que explica à pessoa) e o que a ferramenta escreveu é desfeito por um savepoint."""
    cur = ctx.cur
    if _over_limit(cur, ctx.phone):
        raise ClaudiaUnavailable("limite diário de mensagens com IA")
    turn = Turn(ctx, role, contact)
    catalog = TOOLS[role]
    handlers = {d["name"]: fn for d, fn in catalog}
    user_text = (f"[áudio transcrito] {text}" if audio else text)[:4000]
    messages: list[Any] = _history(cur, ctx.phone) + [{"role": "user", "content": user_text}]
    system = [{"type": "text", "text": PERSONA + "\n\n" + ROLE_TEXT[role]},
              {"type": "text", "text": _situation(turn)}]
    tr = getattr(ctx, "tr", None)
    if tr is not None and getattr(ctx, "meta_id", None) and hasattr(tr, "typing"):
        tr.typing(ctx.meta_id)
    if os.environ.get("CLAUDIA_DRY_RUN") == "1" and _client is None:
        raise ClaudiaUnavailable("modo de teste sem cliente")
    started, usage = time.monotonic(), {"in": 0, "out": 0, "cache_read": 0}
    final = ""
    for _ in range(MAX_STEPS):
        try:
            resp = _create(system=system, tools=[d for d, _ in catalog], messages=messages)
        except Exception as exc:
            log.warning("Dona Claudia (LLM) indisponível: %s", type(exc).__name__)
            raise ClaudiaUnavailable(str(exc)) from exc
        u = getattr(resp, "usage", None)
        if u is not None:
            usage["in"] += getattr(u, "input_tokens", 0) or 0
            usage["out"] += getattr(u, "output_tokens", 0) or 0
            usage["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
        texts = [b.text for b in resp.content if getattr(b, "type", "") == "text" and b.text.strip()]
        if resp.stop_reason == "refusal":
            final = "Desculpe, não consigo ajudar com isso por aqui. Vou deixar a coordenação saber, tudo bem?"
            break
        calls = [b for b in resp.content if getattr(b, "type", "") == "tool_use"]
        if resp.stop_reason != "tool_use" or not calls:
            final = "\n\n".join(texts)
            break
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for call in calls:
            turn.tools_used.append(call.name)
            fn = handlers.get(call.name)
            try:
                if fn is None:
                    raise ApiError(400, "ferramenta desconhecida")
                with cur.connection.transaction():  # savepoint: ferramenta que falha não deixa escrita pela metade
                    out = fn(turn, dict(call.input or {}))
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": out[:6000]})
            except (ApiError, KeyError, TypeError, ValueError) as exc:
                msg = exc.message if isinstance(exc, ApiError) else f"entrada inválida ({type(exc).__name__})"
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": f"Erro: {msg}", "is_error": True})
        messages.append({"role": "user", "content": results})
    else:
        final = "Fiz o que deu por agora. Se faltou algo, me conta de novo com outras palavras?"
    final = final.strip() or "Pronto!"
    log.info("[AI Cost] op=claudia role=%s in=%d out=%d cache_read=%d tools=%s latency=%.1fs", role, usage["in"],
             usage["out"], usage["cache_read"], ",".join(turn.tools_used) or "-", time.monotonic() - started)
    _remember(cur, ctx.phone, "user", user_text)
    _remember(cur, ctx.phone, "assistant", final, {"tools": turn.tools_used, "usage": usage})
    agency = ctx.user["agency_id"] if ctx.user else (contact or {}).get("agency_id")
    enqueue(cur, phone=ctx.phone, kind="text", agency_id=agency, user_id=ctx.user["id"] if ctx.user else None,
            params={"text": final[:4000] if not (turn.buttons or turn.rows) else final[:1024],
                    "buttons": turn.buttons, "rows": turn.rows})


def dump_tools(role: str) -> str:
    """Depuração: o catálogo que o modelo vê."""
    return json.dumps([d for d, _ in TOOLS[role]], ensure_ascii=False, indent=2)
