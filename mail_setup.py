# -*- coding: utf-8 -*-
"""Підключити скриньку Gmail, з якої йдуть листи. Запуск на сервері:  python3 mail_setup.py"""
import getpass
import json
import os
import re
import smtplib
import sys

import mailer


def test(to, site=""):
    """python3 mail_setup.py test адреса [адреса сайту] — листи, що відрізняються однією рисою."""
    c = mailer.conf()
    if not c:
        return print("Пошту ще не підключено. Спершу запустіть: python3 mail_setup.py")
    import base64
    import staff
    dot = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
    page = staff._page('<img src="cid:logo" width="42" height="42" alt=""><div style="font-size:21px;font-weight:bold">'
                       'Перевірка листа</div><p style="font-size:15px">Лист з оформленням і картинкою, без посилань.</p>')
    kinds = [("Перевірка 3: з картинкою, без посилань", "Лист з оформленням, без посилань.", page, "ЛЕЗО (через zapys)", dot)]
    if site:
        kinds += [("Перевірка 4: простий лист з адресою сайту", "Сторінка закладу: %s\n" % site, "", "zapys", None)]
    for subj, text, html, sender, logo in kinds:
        try:
            mailer.deliver(c, mailer.build(c, to, subj, text, html, sender, logo))
            print("Надіслано:", subj)
        except Exception as e:
            print("НЕ надіслано:", subj, "—", type(e).__name__, str(e)[:160])
    print("\nЗа хвилину перевірте %s (і «Спам»), а в скриньці %s — чи не прийшла відмова." % (to, c["user"]))


def main():
    print("Скринька, з якої йтимуть листи працівникам.\n"
          "Потрібен «пароль застосунку» Google (16 літер), а не звичайний пароль від пошти.\n")
    user = input("Адреса Gmail: ").strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", user):
        return print("Це не схоже на адресу пошти. Запустіть ще раз.")
    print("\nВставляйте пароль ПРАВОЮ кнопкою миші, один раз (Ctrl+V тут може не спрацювати).")
    pw = getpass.getpass("Пароль застосунку (на екрані його не видно, це нормально): ")
    pw = re.sub(r"[\s\-\x00-\x1f\x7f]", "", re.sub(r"\x1b\[20[01]~", "", pw)).lower()
    if not re.match(r"^[a-z]{16}$", pw):
        return print("\nЦе не пароль застосунку: у ньому рівно 16 латинських літер, а отримано символів: %d.\n"
                     "Якщо 0 — вставка не спрацювала, якщо 32 — вставилось двічі. Запустіть ще раз." % len(pw))
    print("Пароль отримано: 16 літер.")
    print("Перевіряю, надсилаю пробний лист на цю ж адресу…")
    err = None
    for port in (465, 587):
        c = {"user": user, "password": pw, "host": "smtp.gmail.com", "port": port}
        try:
            mailer.deliver(c, mailer.build(c, user, "Пошту підключено",
                                           "Листи працівникам тепер надсилаються з цієї скриньки.",
                                           "<p>Листи працівникам тепер надсилаються з цієї скриньки.</p>"))
        except smtplib.SMTPAuthenticationError as e:
            return print("\nGoogle не прийняв вхід (код %s). Перевірте, що:\n"
                         "1) пароль застосунку створено саме в скриньці %s;\n"
                         "2) у ній увімкнено двоетапну перевірку.\n"
                         "Потім створіть новий пароль: https://myaccount.google.com/apppasswords" % (e.smtp_code, user))
        except Exception as e:
            err = e
            print("  порт %d: %s: %s" % (port, type(e).__name__, str(e)[:160]))
            continue
        fd = os.open(mailer.CONF, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(c, f)
        os.chmod(mailer.CONF, 0o600)
        if os.geteuid() == 0:                        # файл має читати той, від кого працює сервер
            import pwd
            import subprocess
            who = subprocess.run(["systemctl", "show", "-p", "User", "--value", "botlids-web"],
                                 capture_output=True, text=True).stdout.strip()
            if who and who != "root":
                u = pwd.getpwnam(who)
                os.chown(mailer.CONF, u.pw_uid, u.pw_gid)
        return print("\nГотово: пробний лист надіслано на %s. Перезапускати нічого не треба." % user)
    print("\nЛист не надіслано. Надішліть розробнику рядки вище (пароля в них немає).")


if __name__ == "__main__":
    test(*sys.argv[2:4]) if len(sys.argv) > 2 and sys.argv[1] == "test" else main()
