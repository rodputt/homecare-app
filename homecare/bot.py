"""Bot do WhatsApp: processa a caixa de entrada (wa_inbox) e responde pela fila (wa_outbox).

Cuidadores usam comandos curtos ou os botões das mensagens:
  AGENDA, CHEGUEI, SAÍ, TAREFAS, NOTA <texto>, OCORRÊNCIA <texto> (com URGENTE vira gravidade alta),
  EXTRATO, AJUDA. Foto durante o plantão vira nota com foto; localização completa o check-in/out.
Botões: offer:accept|decline:<convocação>, confirm|cantgo:<plantão>, checkin|late:<plantão>,
  task:<plantão>:<tarefa>, terms:accept|help, extrato.
Familiares: a mensagem é repassada à coordenação. Número desconhecido recebe uma orientação por dia.

Com ANTHROPIC_API_KEY, texto livre e áudio (transcrito em transcribe.py) vão para a Dona Claudia com LLM
(claudia.py), que decide quais destas ações usar e conversa quando nenhuma serve. Botão, localização,
foto e comando exato de uma palavra continuam no caminho fixo abaixo. Se o LLM falhar, vale o menu.

Cada mensagem é processada numa transação própria; erro inesperado tenta de novo e, na terceira vez,
vai para revisão (status review) sem travar a fila.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any

from heroku_app import get_db
from psycopg.types.json import Jsonb

from . import care, claudia
from .accounts import activate
from .audit import audit
from .http import ApiError
from .lines import line_of_user
from .messages import enqueue, hhmm, notify_staff, when
from .payroll import brl
from .shifts import agency_tz, record_response, release

log = logging.getLogger(__name__)
STATE_TTL = timedelta(minutes=15)

MENU = [("agenda", "Minha agenda"), ("cheguei", "Cheguei (check-in)"), ("sai", "Saí (check-out)"),
        ("tarefas", "Tarefas do plantão"), ("nota", "Escrever nota"), ("ocorrencia", "Registrar ocorrência"),
        ("extrato", "Meu extrato")]
ALIASES = {"oi": "ajuda", "ola": "ajuda", "menu": "ajuda", "ajuda": "ajuda", "agenda": "agenda", "escala": "agenda",
           "cheguei": "cheguei", "checkin": "cheguei", "sai": "sai", "saindo": "sai", "checkout": "sai",
           "tarefas": "tarefas", "tarefa": "tarefas", "nota": "nota", "ocorrencia": "ocorrencia",
           "extrato": "extrato", "pagamento": "extrato", "buracos": "buracos"}


def fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", t).strip()


class Ctx:
    def __init__(self, cur: Any, phone: str, user: dict | None, inbox_id: int):
        self.cur, self.phone, self.user, self.inbox_id = cur, phone, user, inbox_id
        self.tz = agency_tz(cur, user["agency_id"]) if user else None

    def reply(self, text: str, buttons: list[tuple[str, str]] | None = None,
              rows: list[tuple[str, str]] | None = None, dedupe_key: str | None = None) -> None:
        enqueue(self.cur, phone=self.phone, kind="text", params={"text": text, "buttons": buttons, "rows": rows},
                agency_id=self.user["agency_id"] if self.user else None,
                user_id=self.user["id"] if self.user else None, dedupe_key=dedupe_key)


# --------------------------------------------------------------------------- estado da conversa

def _get_state(cur: Any, phone: str) -> dict:
    cur.execute("SELECT state, updated_at FROM wa_state WHERE phone = %s", (phone,))
    row = cur.fetchone()
    if row is None or datetime.now(timezone.utc) - row["updated_at"] > STATE_TTL:
        return {}
    return row["state"] or {}


def _set_state(cur: Any, phone: str, state: dict) -> None:
    cur.execute("INSERT INTO wa_state (phone, state, updated_at) VALUES (%s, %s, now()) ON CONFLICT (phone) "
                "DO UPDATE SET state = EXCLUDED.state, updated_at = now()", (phone, Jsonb(state)))


# --------------------------------------------------------------------------- entrada

def process_inbox(transport: Any = None, limit: int = 50) -> dict:
    from .whatsapp import transport as make_transport
    tr = transport or make_transport()
    stats = {"done": 0, "review": 0, "retry": 0}
    db = get_db()
    for _ in range(limit):
        with db.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM wa_inbox WHERE status = 'pending' ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED")
            row = cur.fetchone()
            if row is None:
                break
            try:
                with conn.transaction():
                    handle(cur, row, tr)
                cur.execute("UPDATE wa_inbox SET status = 'done', processed_at = now() WHERE id = %s", (row["id"],))
                stats["done"] += 1
            except Exception:  # noqa: BLE001 - uma mensagem ruim não pode travar a fila
                log.exception("falha ao processar wa_inbox %s", row["id"])
                status = "review" if row["attempts"] + 1 >= 3 else "pending"
                cur.execute("UPDATE wa_inbox SET attempts = attempts + 1, status = %s WHERE id = %s",
                            (status, row["id"]))
                stats["review" if status == "review" else "retry"] += 1
                if status == "pending":
                    break  # tenta de novo no próximo ciclo
    return stats


def handle(cur: Any, row: dict, tr: Any) -> None:
    phone, msg = row["phone"], row["message"]
    cur.execute("SELECT id, agency_id, role, name, email, phone, status FROM users WHERE phone = %s", (phone,))
    user = cur.fetchone()
    ctx = Ctx(cur, phone, user, row["id"])
    ctx.tr, ctx.meta_id = tr, row.get("meta_id")
    if msg.get("kind") == "audio" and (user is not None and user["status"] == "active" or
                                       (user is None and _is_contact(cur, phone))):
        msg = _transcribed(ctx, msg, tr)
        if msg is None:
            return
    if user is None or user["status"] == "disabled":
        if not _family(ctx, msg):
            today = datetime.now(timezone.utc).date().isoformat()
            ctx.reply("Olá! Aqui é a Dona Claudia, assistente da Eça. Este número não está cadastrado na nossa equipe. "
                      "Se você trabalha conosco, peça à coordenação para conferir seu celular no cadastro.", dedupe_key=f"unknown:{phone}:{today}")
        return
    button = msg.get("button") or ""
    try:
        with cur.connection.transaction():  # uma ação que falha no meio não deixa escrita pela metade
            if user["status"] == "invited":
                _invited(ctx, button)
            elif user["role"] == "caregiver":
                _caregiver(ctx, msg, button, tr)
            else:
                _staff(ctx, msg, button)
    except ApiError as exc:
        ctx.reply(f"Não deu certo: {exc.message}.")


def _is_contact(cur: Any, phone: str) -> bool:
    cur.execute("SELECT 1 FROM patient_contacts WHERE phone = %s LIMIT 1", (phone,))
    return cur.fetchone() is not None


def _transcribed(ctx: Ctx, msg: dict, tr: Any) -> dict | None:
    """Áudio -> mensagem de texto marcada como áudio. Sem transcrição, explica e devolve None."""
    from . import transcribe
    if not transcribe.configured():
        ctx.reply("Ainda não consigo ouvir áudios por aqui. Pode escrever, por favor?")
        return None
    try:
        data = b"audio-simulado" if getattr(tr, "simulated", False) else tr.download_media(
            msg["media_id"], max_bytes=transcribe.MAX_BYTES)
        text = transcribe.transcribe(data, msg.get("mime") or "audio/ogg")
    except Exception as exc:  # noqa: BLE001 - áudio ruim não pode travar a fila
        log.warning("áudio não transcrito: %s", exc)
        ctx.reply("Não consegui entender o áudio. Pode mandar de novo ou escrever?")
        return None
    return {**msg, "kind": "text", "text": text, "audio": True}


def _llm(ctx: Ctx, text: str, role: str, contact: dict | None = None, audio: bool = False) -> bool:
    """Tenta a Dona Claudia com LLM. False quando ela não está ligada ou não respondeu (vale o caminho fixo)."""
    if not claudia.enabled() or not text.strip():
        return False
    try:
        with ctx.cur.connection.transaction():
            claudia.respond(ctx, text, role=role, contact=contact, audio=audio)
        return True
    except claudia.ClaudiaUnavailable:
        return False


def _family(ctx: Ctx, msg: dict) -> bool:
    cur = ctx.cur
    cur.execute("SELECT c.id, c.name, c.relation, p.name AS patient, p.agency_id, p.service_line FROM patient_contacts c "
                "JOIN patients p ON p.id = c.patient_id WHERE c.phone = %s ORDER BY c.id LIMIT 1", (ctx.phone,))
    contact = cur.fetchone()
    if contact is None:
        return False
    if msg.get("kind") == "text" and not msg.get("button") and _llm(
            ctx, msg.get("text") or "", "family", contact, bool(msg.get("audio"))):
        return True
    text = msg.get("text") or f"[{msg.get('kind')}]"
    notify_staff(cur, contact["agency_id"], f"Mensagem de {contact['name']} (família de {contact['patient']}, "
                 f"{ctx.phone}): {text[:800]}", f"fwd:{ctx.inbox_id}", line=contact["service_line"])
    enqueue(cur, phone=ctx.phone, kind="text", agency_id=contact["agency_id"],
            params={"text": "Recebemos sua mensagem e a coordenação vai responder em breve."},
            dedupe_key=f"fwd-ack:{ctx.phone}:{datetime.now(timezone.utc):%Y-%m-%dT%H}")
    return True


def _invited(ctx: Ctx, button: str) -> None:
    if button == "terms:accept":
        activate(ctx.cur, ctx.user["id"], channel="whatsapp")
        ctx.reply(f"Tudo certo, {ctx.user['name'].split()[0]}! Sua conta está ativa. Por aqui você recebe as "
                  "convocações, faz check-in e registra o plantão.", rows=MENU)
    elif button == "terms:help":
        notify_staff(ctx.cur, ctx.user["agency_id"], f"{ctx.user['name']} ({ctx.phone}) tem dúvidas sobre o convite.",
                     f"terms-help:{ctx.inbox_id}", line=line_of_user(ctx.cur, ctx.user["id"]))
        ctx.reply("A coordenação vai entrar em contato para tirar suas dúvidas.")
    else:
        ctx.reply("Para começar, aceite o contrato e o termo de privacidade do convite.",
                  buttons=[("terms:accept", "Aceito"), ("terms:help", "Tenho dúvidas")])


# --------------------------------------------------------------------------- cuidador

def _own_shift(ctx: Ctx, shift_id: int, *, lock: bool = True) -> dict:
    ctx.cur.execute("SELECT * FROM shifts WHERE id = %s AND caregiver_id = %s" + (" FOR UPDATE" if lock else ""),
                    (shift_id, ctx.user["id"]))
    sh = ctx.cur.fetchone()
    if sh is None:
        raise ApiError(404, "plantão não encontrado")
    return sh


def _patient_name(ctx: Ctx, shift: dict) -> str:
    ctx.cur.execute("SELECT name FROM patients WHERE id = %s", (shift["patient_id"],))
    return ctx.cur.fetchone()["name"]


def _in_progress(ctx: Ctx) -> dict | None:
    ctx.cur.execute("SELECT * FROM shifts WHERE caregiver_id = %s AND status = 'in_progress' "
                    "ORDER BY starts_at LIMIT 1 FOR UPDATE", (ctx.user["id"],))
    return ctx.cur.fetchone()


def _caregiver(ctx: Ctx, msg: dict, button: str, tr: Any) -> None:
    state = _get_state(ctx.cur, ctx.phone)
    if button:
        _set_state(ctx.cur, ctx.phone, {})
        return _button(ctx, button)
    kind = msg.get("kind")
    if kind == "location":
        return _location(ctx, msg["lat"], msg["lng"])
    if kind == "image":
        return _photo(ctx, msg, tr)
    if kind != "text":
        return ctx.reply("Por enquanto eu entendo texto, áudio, fotos e localização.")
    text = msg.get("text") or ""
    folded = fold(text)
    first, _, rest_folded = folded.partition(" ")
    command = ALIASES.get(first)
    rest = text.strip().split(None, 1)[1] if rest_folded else ""
    if command is None and state.get("await") in ("nota", "ocorrencia"):
        _set_state(ctx.cur, ctx.phone, {})
        return _note(ctx, text) if state["await"] == "nota" else _incident(ctx, text)
    # Comando exato ("agenda", "cheguei", "nota <texto>") segue o caminho fixo; o resto vai para o LLM.
    exact = command is not None and (not rest_folded or command in ("nota", "ocorrencia"))
    if not exact and _llm(ctx, text, "caregiver", audio=bool(msg.get("audio"))):
        _set_state(ctx.cur, ctx.phone, {})
        return None
    _set_state(ctx.cur, ctx.phone, {})
    if command == "agenda":
        return _agenda(ctx)
    if command == "cheguei":
        return _check_in(ctx, None)
    if command == "sai":
        return _check_out(ctx)
    if command == "tarefas":
        return _tasks(ctx)
    if command in ("nota", "ocorrencia"):
        if rest:
            return _note(ctx, rest) if command == "nota" else _incident(ctx, rest)
        _set_state(ctx.cur, ctx.phone, {"await": command})
        return ctx.reply("Pode escrever a nota." if command == "nota"
                         else "Descreva a ocorrência. Se for grave, comece com URGENTE.")
    if command == "extrato":
        return _extrato(ctx)
    return ctx.reply(f"Oi, {ctx.user['name'].split()[0]}! Aqui é a Dona Claudia, da Eça. O que você precisa?", rows=MENU)


def _button(ctx: Ctx, button: str) -> None:
    parts = button.split(":")
    action = parts[0]
    if button in MENU_IDS:
        return _caregiver(ctx, {"kind": "text", "text": button}, "", None)
    if action == "offer" and len(parts) == 3 and parts[2].isdigit():
        return _offer(ctx, int(parts[2]), parts[1] == "accept")
    if action in ("confirm", "cantgo", "checkin", "late") and len(parts) == 2 and parts[1].isdigit():
        sid = int(parts[1])
        if action == "checkin":
            return _check_in(ctx, sid)
        shift = _own_shift(ctx, sid)
        patient = _patient_name(ctx, shift)
        if action == "confirm":
            audit(ctx.cur, ctx.user["agency_id"], ctx.user["id"], "shift:reminder_confirmed", "shifts", sid)
            return ctx.reply(f"Confirmado! Plantão com {patient} {when(shift['starts_at'], ctx.tz)} confirmado.")
        if action == "late":
            notify_staff(ctx.cur, ctx.user["agency_id"], f"{ctx.user['name']} avisou que vai atrasar para o plantão "
                         f"com {patient} ({when(shift['starts_at'], ctx.tz)}).", f"late:{sid}", line=line_of_user(ctx.cur, ctx.user["id"]))
            return ctx.reply("Avisamos a coordenação. Quando chegar, mande CHEGUEI.")
        # cantgo: devolve o plantão para a fila e avisa a coordenação na hora.
        if shift["status"] in ("offered", "confirmed"):
            release(ctx.cur, shift, ctx.user, "cuidador avisou pelo WhatsApp que não vai conseguir ir")
        notify_staff(ctx.cur, ctx.user["agency_id"], f"ATENÇÃO: {ctx.user['name']} não vai ao plantão com {patient} "
                     f"({when(shift['starts_at'], ctx.tz)}). O plantão voltou para a lista de buracos.", f"cantgo:{sid}", line=line_of_user(ctx.cur, ctx.user["id"]))
        return ctx.reply("Entendido. Avisamos a coordenação, que vai buscar outra pessoa.")
    if action == "task" and len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
        shift = _own_shift(ctx, int(parts[1]))
        care.complete_task(ctx.cur, shift, int(parts[2]), ctx.user)
        return _tasks(ctx, done_now=True)
    if action == "terms":
        return ctx.reply("Seu cadastro já está ativo.", rows=MENU)
    if action == "extrato":
        return _extrato(ctx)
    return ctx.reply("Não reconheci essa opção.", rows=MENU)


MENU_IDS = {k for k, _ in MENU}


def _offer(ctx: Ctx, offer_id: int, accepted: bool) -> None:
    cur = ctx.cur
    cur.execute("SELECT o.*, sh.status AS shift_status FROM shift_offers o JOIN shifts sh ON sh.id = o.shift_id "
                "WHERE o.id = %s AND o.caregiver_id = %s", (offer_id, ctx.user["id"]))
    offer = cur.fetchone()
    if offer is None:
        return ctx.reply("Não encontrei essa convocação.")
    if offer["response"] != "pending":
        label = {"accepted": "já foi aceita", "declined": "já foi recusada", "expired": "expirou (prazo de resposta)",
                 "withdrawn": "foi cancelada pela coordenação"}[offer["response"]]
        return ctx.reply(f"Essa convocação {label}.")
    shift = _own_shift(ctx, offer["shift_id"])
    record_response(cur, shift, accepted, ctx.user, "whatsapp")
    patient = _patient_name(ctx, shift)
    if accepted:
        return ctx.reply(f"Plantão confirmado: {patient}, {when(shift['starts_at'], ctx.tz)} até "
                         f"{hhmm(shift['ends_at'], ctx.tz)}. Você recebe um lembrete na véspera.")
    return ctx.reply("Recusa registrada. Obrigada por avisar.")


def _agenda(ctx: Ctx) -> None:
    now = datetime.now(timezone.utc)
    ctx.cur.execute("SELECT sh.*, p.name AS patient FROM shifts sh JOIN patients p ON p.id = sh.patient_id "
                    "WHERE sh.caregiver_id = %s AND sh.status IN ('offered', 'confirmed', 'in_progress') "
                    "AND sh.ends_at > %s AND sh.starts_at < %s ORDER BY sh.starts_at LIMIT 15",
                    (ctx.user["id"], now, now + timedelta(days=7)))
    rows = ctx.cur.fetchall()
    if not rows:
        return ctx.reply("Você não tem plantões nos próximos 7 dias.")
    lines = []
    for r in rows:
        tag = {"offered": " (convocação: responda!)", "in_progress": " (em andamento)"}.get(r["status"], "")
        lines.append(f"• {when(r['starts_at'], ctx.tz)}–{hhmm(r['ends_at'], ctx.tz)} {r['patient']}{tag}")
    ctx.reply("Seus próximos plantões:\n" + "\n".join(lines))


def _check_in(ctx: Ctx, shift_id: int | None) -> None:
    if shift_id is None:
        shift = care.current_shift_for(ctx.cur, ctx.user["id"])
        if shift is None:
            return ctx.reply("Não achei plantão para começar agora (o check-in abre 30 minutos antes do início).")
        shift = _own_shift(ctx, shift["id"])
    else:
        shift = _own_shift(ctx, shift_id)
    if shift["status"] == "in_progress":
        return ctx.reply("Seu check-in já está registrado.")
    done = care.check_in(ctx.cur, shift, ctx.user, method="whatsapp")
    n = len(care.shift_tasks(ctx.cur, done))
    ctx.reply(f"Check-in às {hhmm(datetime.now(timezone.utc), ctx.tz)} com {_patient_name(ctx, done)}. Bom plantão! "
              f"Envie sua localização (clipe > Localização) para completar o registro."
              + (f" Há {n} tarefas no plano: mande TAREFAS." if n else ""))


def _check_out(ctx: Ctx) -> None:
    shift = _in_progress(ctx)
    if shift is None:
        return ctx.reply("Você não tem plantão em andamento.")
    tasks = care.shift_tasks(ctx.cur, shift)
    pending = [t["title"] for t in tasks if t["required"] and not t["done_at"]]
    done = care.check_out(ctx.cur, shift, ctx.user, method="whatsapp")
    msg = f"Check-out às {hhmm(datetime.now(timezone.utc), ctx.tz)}. Obrigada por hoje, {ctx.user['name'].split()[0]}. Bom descanso!"
    if pending:
        msg += " Ficaram sem marcar: " + ", ".join(pending[:5]) + ". Se fez, avise a coordenação."
        notify_staff(ctx.cur, ctx.user["agency_id"], f"Plantão de {ctx.user['name']} com {_patient_name(ctx, done)} "
                     f"terminou com tarefas sem marcar: {', '.join(pending[:5])}.", f"tasks-pending:{done['id']}", line=line_of_user(ctx.cur, ctx.user["id"]))
    ctx.reply(msg)


def _tasks(ctx: Ctx, done_now: bool = False) -> None:
    shift = _in_progress(ctx)
    if shift is None:
        return ctx.reply("As tarefas aparecem depois do check-in.")
    tasks = care.shift_tasks(ctx.cur, shift)
    todo = [t for t in tasks if not t["done_at"]]
    if not tasks:
        return ctx.reply("Este plantão não tem tarefas cadastradas.")
    if not todo:
        return ctx.reply("Todas as tarefas do plantão estão feitas. Obrigada!")
    head = "Feito! " if done_now else ""
    rows = [(f"task:{shift['id']}:{t['id']}", t["title"][:24]) for t in todo[:10]]
    ctx.reply(f"{head}Faltam {len(todo)} tarefas. Toque numa tarefa para marcar como feita.", rows=rows)


def _note(ctx: Ctx, text: str, photo_key: str | None = None) -> None:
    shift = _in_progress(ctx) or _recent_completed(ctx)
    if shift is None:
        return ctx.reply("Notas só durante o plantão (depois do check-in).")
    care.add_note(ctx.cur, shift, ctx.user, body=text[:2000] or None, photo_key=photo_key, source="whatsapp")
    ctx.reply("Nota registrada no prontuário do plantão.")


def _incident(ctx: Ctx, text: str) -> None:
    shift = _in_progress(ctx) or _recent_completed(ctx)
    if shift is None:
        return ctx.reply("Ocorrência fora do plantão: ligue para a coordenação.")
    severity = "high" if fold(text).startswith("urgente") else "medium"
    care.add_incident(ctx.cur, shift, ctx.user, severity=severity, description=text[:2000])
    extra = " Em emergência médica, ligue 192 (SAMU)." if severity == "high" else ""
    ctx.reply("Ocorrência registrada e a coordenação foi avisada." + extra)


def _recent_completed(ctx: Ctx) -> dict | None:
    ctx.cur.execute("SELECT * FROM shifts WHERE caregiver_id = %s AND status = 'completed' "
                    "AND ends_at > now() - interval '2 hours' ORDER BY ends_at DESC LIMIT 1", (ctx.user["id"],))
    return ctx.cur.fetchone()


def _photo(ctx: Ctx, msg: dict, tr: Any) -> None:
    shift = _in_progress(ctx)
    if shift is None:
        return ctx.reply("Fotos só durante o plantão (depois do check-in).")
    key = None
    try:
        from s3_uploads import get_storage
        data = tr.download_media(msg["media_id"])
        key = get_storage().save(data, folder=f"a{ctx.user['agency_id']}").key
    except Exception as exc:  # noqa: BLE001 - sem foto, a legenda ainda vira nota
        log.warning("foto não salva: %s", exc)
    if key is None and not msg.get("text"):
        return ctx.reply("Não consegui salvar a foto. Tente de novo ou escreva a nota.")
    care.add_note(ctx.cur, shift, ctx.user, body=msg.get("text") or None, photo_key=key, source="whatsapp")
    ctx.reply("Foto registrada no plantão." if key else "Não consegui salvar a foto, mas a legenda virou nota.")


def _location(ctx: Ctx, lat: float, lng: float) -> None:
    """Localização enviada pelo WhatsApp: vira a posição ao vivo do cuidador (vale por algumas horas)
    e, se for logo depois do check-in ou do check-out, também a prova de presença do plantão."""
    care.update_live_location(ctx.cur, ctx.user["id"], lat, lng, source="whatsapp")
    shift = _in_progress(ctx) or _recent_completed(ctx)
    if shift is None:
        return ctx.reply("Recebi sua localização, obrigada! Assim a coordenação sabe que você está por perto "
                         "quando surgir um plantão. Ela vale por 2 horas.")
    care.set_location(ctx.cur, shift, lat, lng, ctx.user)
    ctx.reply("Localização registrada no plantão.")


def _extrato(ctx: Ctx) -> None:
    ctx.cur.execute("SELECT status, count(*) AS n, sum(total_cents) AS total FROM pay_items WHERE caregiver_id = %s "
                    "AND created_at >= date_trunc('month', now()) AND status <> 'void' GROUP BY status",
                    (ctx.user["id"],))
    rows = {r["status"]: r for r in ctx.cur.fetchall()}
    if not rows:
        return ctx.reply("Nenhum plantão realizado neste mês ainda.")
    label = {"pending": "a aprovar", "approved": "aprovado", "paid": "pago", "disputed": "em contestação"}
    lines = [f"• {label[s]}: {rows[s]['n']} plantões, {brl(rows[s]['total'] or 0)}" for s in label if s in rows]
    ctx.reply("Seu extrato do mês (valores brutos; o pago é o líquido da folha):\n" + "\n".join(lines))


# --------------------------------------------------------------------------- equipe

def _staff(ctx: Ctx, msg: dict, button: str) -> None:
    text = msg.get("text") or ""
    if (msg.get("kind") == "text" and not button and fold(text) != "buracos"
            and _llm(ctx, text, "staff", audio=bool(msg.get("audio")))):
        return None
    if fold(msg.get("text") or "").startswith("buracos"):
        now = datetime.now(timezone.utc)
        ctx.cur.execute("SELECT sh.starts_at, sh.status, p.name FROM shifts sh JOIN patients p ON p.id = sh.patient_id "
                        "WHERE sh.agency_id = %s AND sh.status IN ('open', 'offered') AND sh.starts_at > %s "
                        "AND sh.starts_at < %s ORDER BY sh.starts_at LIMIT 15",
                        (ctx.user["agency_id"], now, now + timedelta(hours=48)))
        rows = ctx.cur.fetchall()
        if not rows:
            return ctx.reply("Nenhum buraco nas próximas 48h.")
        return ctx.reply("Buracos nas próximas 48h:\n" + "\n".join(
            f"• {when(r['starts_at'], ctx.tz)} {r['name']} ({'convocado' if r['status'] == 'offered' else 'aberto'})"
            for r in rows))
    ctx.reply("Para a equipe, o WhatsApp manda alertas. Mande BURACOS para ver os plantões descobertos das próximas "
              "48h; o resto fica no painel.")
