"""Notifications: always in-app, plus optional e-mail when SMTP env vars are set.

    SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, SMTP_FROM
"""
import os
import smtplib
from email.message import EmailMessage

import db


def email_enabled() -> bool:
    return bool(os.environ.get("SMTP_HOST"))


def send_email(to_addr: str, subject: str, body: str) -> bool:
    host = os.environ.get("SMTP_HOST")
    if not host or not to_addr or to_addr.endswith(".local"):
        return False
    try:
        msg = EmailMessage()
        msg["From"] = os.environ.get("SMTP_FROM", os.environ.get("SMTP_USER", "noreply@lostfound.app"))
        msg["To"] = to_addr
        msg["Subject"] = subject
        msg.set_content(body)
        with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", 587)), timeout=10) as s:
            s.starttls()
            if os.environ.get("SMTP_USER"):
                s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            s.send_message(msg)
        return True
    except Exception:
        return False


def notify_user(user_id, title, message):
    """Store an in-app notification and (if configured) e-mail it."""
    if not user_id:
        return
    db.add_notification(user_id, title, message)
    u = db.get_user(user_id)
    if u:
        send_email(u["email"], f"[Smart Lost & Found] {title}", message)
