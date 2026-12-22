# -*- coding: utf-8 -*-
"""Листи закладів: одна скринька на весь сервер (mail.json поруч із web.py).

mail.json створює mail_setup.py — пароль вводять на сервері, у коді його немає.
"""
import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate

HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(HERE, "mail.json")


def conf():
    try:
        with open(CONF, encoding="utf-8") as f:
            c = json.load(f)
        return c if c.get("user") and c.get("password") else None
    except (OSError, ValueError):
        return None


def ready():
    return conf() is not None


def build(c, to, subject, text, html="", sender="zapys", logo=None):
    """Лист лише з ASCII-байтів (base64) і з датою: якщо сервер дорогою щось перекодує, підпис DKIM
    не зійдеться, і Gmail заблокує лист (550 5.7.30). Message-ID ставить сам Gmail."""
    m = EmailMessage()
    clean = lambda s: " ".join(str(s or "").split())
    m["Subject"] = clean(subject)
    m["From"] = formataddr((clean(sender), c["user"]))
    m["To"] = clean(to)
    m["Date"] = formatdate(localtime=False, usegmt=False)
    m.set_content(text, cte="base64")
    if html:
        m.add_alternative(html, subtype="html", cte="base64")
    if html and logo:
        m.get_payload()[1].add_related(logo, "image", "png", cid="<logo>")
    return m


def deliver(c, m):
    ctx = ssl.create_default_context()
    host, port = c.get("host") or "smtp.gmail.com", int(c.get("port") or 465)
    if port == 465:
        s = smtplib.SMTP_SSL(host, port, local_hostname="[127.0.0.1]", timeout=15, context=ctx)
    else:
        s = smtplib.SMTP(host, port, local_hostname="[127.0.0.1]", timeout=15)
        s.starttls(context=ctx)
    try:
        s.ehlo()
        # лише один спосіб входу: smtplib.login після відмови пробує другий, Gmail обриває звʼязок, і причина губиться
        s.user, s.password = c["user"], c["password"]
        s.auth("PLAIN", s.auth_plain)
        s.send_message(m)
    finally:
        try:
            s.quit()
        except Exception:
            pass


def send(to, subject, text, html, sender="zapys", logo=None):
    """True — пошта прийняла лист. Причину відмови пишемо в журнал сервера без пароля й тексту листа."""
    c = conf()
    if not c:
        return False
    try:
        deliver(c, build(c, to, subject, text, html, sender, logo))
        return True
    except Exception as e:
        print("mail:", type(e).__name__, str(e)[:200], flush=True)
        return False
