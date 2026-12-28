"""E-mail transacional mínimo: códigos de acesso e convites.

SMTP_URL no formato smtp://usuario:senha@host:587 (STARTTLS) ou smtps://...:465. MAIL_FROM é o remetente.
Sem SMTP_URL: em desenvolvimento a mensagem vai para o log; no Heroku o envio por e-mail fica indisponível.
Em testes (app.config["MAIL_OUTBOX"] = lista), as mensagens vão para a lista.
"""
from __future__ import annotations

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import unquote, urlsplit

from flask import current_app

log = logging.getLogger(__name__)


class MailUnavailable(RuntimeError):
    pass


def available() -> bool:
    from .play_review import active
    if active():
        return False
    return bool(os.getenv("SMTP_URL")) or "MAIL_OUTBOX" in current_app.config or not os.getenv("DYNO")


def send(to: str, subject: str, text: str) -> None:
    from .play_review import active
    if active():
        raise MailUnavailable("e-mail externo desativado na revisão")
    outbox = current_app.config.get("MAIL_OUTBOX")
    if outbox is not None:
        outbox.append({"to": to, "subject": subject, "text": text})
        return
    url = os.getenv("SMTP_URL")
    if not url:
        if os.getenv("DYNO"):
            raise MailUnavailable("e-mail não configurado (SMTP_URL)")
        log.warning("e-mail (sem SMTP_URL, só no log de desenvolvimento) para %s: %s\n%s", to, subject, text)
        return
    u = urlsplit(url)
    msg = EmailMessage()
    msg["From"] = os.getenv("MAIL_FROM") or unquote(u.username or "")
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    ctx = ssl.create_default_context()
    if u.scheme == "smtps":
        server: smtplib.SMTP = smtplib.SMTP_SSL(u.hostname, u.port or 465, timeout=15, context=ctx)
    else:
        server = smtplib.SMTP(u.hostname, u.port or 587, timeout=15)
        server.starttls(context=ctx)
    with server:
        if u.username:
            server.login(unquote(u.username), unquote(u.password or ""))
        server.send_message(msg)
