"""Worker (Procfile: worker: python worker.py).

A cada ciclo, para cada empresa: gera os plantões que faltam no horizonte (padrão 28 dias), expira
convocações sem resposta, manda lembretes, avisa falta de check-in e buracos, e o resumo do dia da família.
Depois processa as mensagens recebidas no WhatsApp e envia a fila de saída.
Tudo é idempotente: rodar duas vezes não duplica nada, e dois workers se revezam por um advisory lock.
"""
from __future__ import annotations

import logging
import os
import signal
import time
from datetime import datetime, timedelta

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

from heroku_app import get_db
from homecare import agenda, jobs
from homecare.bot import process_inbox
from homecare.shifts import agency_tz, generate_shifts, transition
from homecare.whatsapp import WAKE_CHANNEL, dispatch_outbox, transport

log = logging.getLogger("worker")
LOCK_KEY = 727_101
_stop = False


def expire_offers(cur, agency_id: int) -> int:
    """Convocação sem resposta no prazo conta como recusa (CLT art. 452-A, § 3º): o plantão volta a abrir."""
    cur.execute(
        "SELECT o.id AS offer_id, sh.* FROM shift_offers o JOIN shifts sh ON sh.id = o.shift_id "
        "WHERE sh.agency_id = %s AND o.response = 'pending' AND o.expires_at < now() AND sh.status = 'offered' "
        "FOR UPDATE OF o, sh", (agency_id,))
    n = 0
    for row in cur.fetchall():
        offer_id = row.pop("offer_id")
        cur.execute("UPDATE shift_offers SET response = 'expired', responded_at = now() WHERE id = %s", (offer_id,))
        transition(cur, row, "open", None, caregiver_id=None)
        n += 1
    return n


def run_once(horizon_days: int | None = None, tr=None) -> dict:
    horizon = horizon_days or int(os.getenv("SCHEDULE_HORIZON_DAYS", "28"))
    stats = {"agencies": 0, "shifts_created": 0, "offers_expired": 0, "reminders": 0, "gap_alerts": 0,
             "summaries": 0, "skipped": False}
    with get_db().connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_xact_lock(%s) AS ok", (LOCK_KEY,))
        if not cur.fetchone()["ok"]:
            stats["skipped"] = True
            return stats
        cur.execute("SELECT id FROM agencies ORDER BY id")
        for agency_id in [r["id"] for r in cur.fetchall()]:
            tz = agency_tz(cur, agency_id)
            now = datetime.now(tz)
            today = now.date()
            stats["shifts_created"] += generate_shifts(cur, agency_id, today, today + timedelta(days=horizon))
            stats["offers_expired"] += expire_offers(cur, agency_id)
            # O que a família marcou, a Dona Claudia escala sozinha (a central só cuida do que sobrar perto da hora).
            stats["autofill"] = stats.get("autofill", 0) + agenda.autofill(cur, agency_id, now)
            stats["reminders"] += jobs.reminders(cur, agency_id, tz, now)
            stats["missing_checkins"] = jobs.missing_checkins(cur, agency_id, tz, now)
            stats["gap_alerts"] += jobs.gap_alerts(cur, agency_id, tz, now)
            stats["summaries"] += jobs.family_summaries(cur, agency_id, tz, now)
            stats["agencies"] += 1
        cur.execute("DELETE FROM wa_chat WHERE created_at < now() - interval '30 days'")  # memória da Dona Claudia
    tr = tr or transport()
    stats["inbox"] = process_inbox(tr)
    stats["outbox"] = dispatch_outbox(tr)
    return stats


def run_messages(tr=None) -> dict:
    """Caminho rápido: só as mensagens (entrada e saída), sem a agenda. Roda quando o banco avisa
    que chegou mensagem ou entrou algo na fila (código de login, resposta da Dona Claudia)."""
    tr = tr or transport()
    return {"inbox": process_inbox(tr), "outbox": dispatch_outbox(tr)}


class Waker:
    """Conexão dedicada com LISTEN wa_wake. Se cair, reconecta; sem ela, o worker volta ao ciclo fixo."""

    def __init__(self) -> None:
        self.conn = None

    def _connect(self) -> None:
        import psycopg
        try:
            self.conn = psycopg.connect(get_db().url, autocommit=True)
            self.conn.execute(f"LISTEN {WAKE_CHANNEL}")
        except Exception:  # noqa: BLE001
            log.exception("LISTEN indisponível; seguindo só com o ciclo fixo")
            self.conn = None

    def wait(self, seconds: float) -> bool:
        """Espera até `seconds` por um aviso. True se acordou por aviso."""
        if self.conn is None or self.conn.closed:
            self._connect()
        if self.conn is None:
            time.sleep(min(seconds, 1.0))
            return False
        try:
            woke = False
            for _ in self.conn.notifies(timeout=min(seconds, 1.0), stop_after=1):
                woke = True
            if woke:  # junta avisos em rajada num ciclo só
                for _ in self.conn.notifies(timeout=0.2):
                    pass
            return woke
        except Exception:  # noqa: BLE001
            log.exception("LISTEN caiu; reconectando")
            try:
                self.conn.close()
            except Exception:  # noqa: BLE001
                pass
            self.conn = None
            return False


def _handle_stop(*_):
    global _stop
    _stop = True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, _handle_stop)
    # Mensagens precisam de resposta rápida: o ciclo padrão é de 30 s (a agenda é idempotente).
    interval = int(os.getenv("WORKER_INTERVAL_SECONDS", "30"))
    from homecare import create_app
    app = create_app()  # contexto para storage de fotos e configuração
    ctx = app.app_context()
    ctx.push()
    waker = Waker()
    next_full = 0.0
    woke = False
    while not _stop:
        try:
            if time.monotonic() >= next_full:
                next_full = time.monotonic() + interval
                log.info("ciclo: %s", run_once())
            elif woke:
                log.info("mensagens: %s", run_messages())
        except Exception:  # noqa: BLE001 - o worker não pode morrer por um ciclo ruim
            log.exception("ciclo falhou")
        woke = False
        while not _stop and not woke and time.monotonic() < next_full:
            woke = waker.wait(next_full - time.monotonic())


if __name__ == "__main__":
    main()
