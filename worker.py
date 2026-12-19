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
from homecare import jobs
from homecare.bot import process_inbox
from homecare.shifts import agency_tz, generate_shifts, transition
from homecare.whatsapp import dispatch_outbox, transport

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
    while not _stop:
        try:
            log.info("ciclo: %s", run_once())
        except Exception:  # noqa: BLE001 - o worker não pode morrer por um ciclo ruim
            log.exception("ciclo falhou")
        for _ in range(interval):
            if _stop:
                break
            time.sleep(1)


if __name__ == "__main__":
    main()
