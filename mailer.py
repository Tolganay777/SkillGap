"""Электрондық пошта: Gmail SMTP арқылы нақты жіберу (тегін).

Баптау екі жолдың бірімен беріледі:
  1) mail_config.json файлы (server.py жанында):
       {"gmail": "skillgap.kz@gmail.com", "app_password": "abcd efgh ijkl mnop"}
  2) орта айнымалылары: SKILLGAP_GMAIL және SKILLGAP_GMAIL_APP_PASSWORD.

Gmail үшін кәдімгі құпиясөз емес, 16 әріпті «қолданба құпиясөзі» керек:
https://myaccount.google.com/apppasswords (екі қадамды растау қосулы болуы тиіс).
"""
import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

from security import valid_email

CONFIG_FILE = Path(__file__).resolve().parent / "mail_config.json"
SENDER_NAME = "SkillGap"

# Автотестер үшін: (to, subject, body, attachments) қабылдайтын функция
TEST_TRANSPORT = None


class MailError(ValueError):
    """Хат жіберілмеді (пайдаланушыға түсінікті мәтін)."""


def config():
    user = os.environ.get("SKILLGAP_GMAIL", "")
    password = os.environ.get("SKILLGAP_GMAIL_APP_PASSWORD", "")
    if not (user and password) and CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            user, password = data.get("gmail", ""), data.get("app_password", "")
        except (OSError, ValueError):
            pass
    return {"user": user.strip(), "password": password.replace(" ", "")}


def is_configured():
    if TEST_TRANSPORT is not None:
        return True
    c = config()
    return valid_email(c["user"]) and bool(c["password"])


def _ssl_context():
    try:
        import certifi                      # macOS python.org нұсқасында сертификаттар үшін
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def send(to, subject, body, attachments=()):
    """attachments: [(файл атауы, bytes, mime-түр)]"""
    to = (to or "").strip()
    if not valid_email(to):
        raise MailError("Алушының электрондық поштасы қате")
    if TEST_TRANSPORT is not None:
        TEST_TRANSPORT(to, subject, body, list(attachments))
        return
    if not is_configured():
        raise MailError("Пошта бапталмаған: mail_config.json файлына Gmail мекенжайы мен "
                        "қолданба құпиясөзін жазыңыз (README қараңыз)")
    c = config()
    msg = EmailMessage()
    msg["From"] = formataddr((SENDER_NAME, c["user"]))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="skillgap.local")
    msg.set_content(body)
    for name, data, mime in attachments:
        main, sub = mime.split("/", 1)
        msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as server:
            server.starttls(context=_ssl_context())
            try:
                server.login(c["user"], c["password"])
            except (smtplib.SMTPAuthenticationError, smtplib.SMTPServerDisconnected) as error:
                raise MailError("Gmail логині немесе қолданба құпиясөзі қате") from error
            server.send_message(msg)
    except MailError:
        raise
    except (OSError, smtplib.SMTPException) as error:
        raise MailError(f"Хат жіберілмеді: {error}") from error
