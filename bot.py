#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Бот прийому заявок і запису на послуги.

Один файл, тільки стандартна бібліотека Python 3.9+.
Нічого встановлювати не треба: ні pip, ні віртуального оточення.

Запуск:   python3 bot.py              (клієнт у теці скрипта)
          python3 bot.py clients/lezo (конкретний клієнт)

Два режими, вмикаються самим конфігом:
  · без "masters" — один спільний графік, ціна в послузі
  · з "masters"   — у кожного майстра свій графік, свої послуги та свої ціни
"""

import calendar
import json
import os
import re
import http.client
import socket
import sqlite3
import ssl
from contextlib import contextmanager
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import uuid
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import slots                     # спільні правила розкладу: бот і сторінка
import tgbot                     # ключ бота закладу і його стан

try:
    from zoneinfo import ZoneInfo
except ImportError:                                    # Python 3.8
    ZoneInfo = None

# Тека клієнта. Передається аргументом, інакше береться тека самого скрипта.
# Саме тут і живе масштабування: один bot.py — скільки завгодно клієнтів.
#     python bot.py clients/lezo
#     python bot.py clients/bronza
# У кожного своя config.json і своя база заявок, вони ніяк не перетинаються.
HERE = (os.path.abspath(sys.argv[1]) if len(sys.argv) > 1
        else os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(HERE, "config.json")
DB_PATH = os.path.join(HERE, "zayavky.db")
API = "https://api.telegram.org/bot{token}/{method}"
API_HOST = "api.telegram.org"

WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"]
MONTHS = ["січня", "лютого", "березня", "квітня", "травня", "червня",
          "липня", "серпня", "вересня", "жовтня", "листопада", "грудня"]
MONTHS_NOM = ["Січень", "Лютий", "Березень", "Квітень", "Травень", "Червень",
              "Липень", "Серпень", "Вересень", "Жовтень", "Листопад", "Грудень"]
MONTHS_SHORT = ["Січ", "Лют", "Бер", "Кві", "Тра", "Чер",
                "Лип", "Сер", "Вер", "Жов", "Лис", "Гру"]


# --------------------------------------------------------------------------
# Конфіг
# --------------------------------------------------------------------------

def load_config():
    if not os.path.exists(CONFIG_PATH):
        sys.exit("Нема config.json у теці %s" % HERE)
    with open(CONFIG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    first = cfg.get("token", "")
    cfg["token"] = os.environ.get("BOT_TOKEN") or tgbot.token(os.path.dirname(HERE), os.path.basename(HERE), cfg)
    if tgbot.bot_id(first) != tgbot.bot_id(cfg["token"]):
        cfg["miniapp_link"] = ""             # пряме посилання на застосунок належить старому боту
    if not cfg.get("admin_ids"):
        print("! У config.json порожній admin_ids — заявки нікому надсилати.\n"
              "  Напишіть боту /id, він підкаже ваш номер.", file=sys.stderr)
    return cfg


CFG = slots.LiveCfg(load_config())   # послуги й майстри — завжди свіжі з кабінету
CFG["_db"] = DB_PATH      # графік майстрів із «Моє портфоліо» в кабінеті (slots.week_of)


def tz():
    if ZoneInfo is None:
        return None
    try:
        return ZoneInfo(CFG.get("timezone", "Europe/Kyiv"))
    except Exception:
        return None


def now():
    return datetime.now(tz())


def parse_dt(value):
    """Час із бази. Старі записи могли зберегтись без часової зони
    (на Windows Python не має бази зон), тому зону добиваємо тут —
    інакше порівняння з now() падає з TypeError."""
    try:
        d = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if d.tzinfo is None and tz() is not None:
        d = d.replace(tzinfo=tz())
    return d


def step_minutes():
    return slots.step_minutes(CFG)


# --------------------------------------------------------------------------
# Майстри та послуги
# --------------------------------------------------------------------------

def masters():
    """Список майстрів. Порожній список = режим без майстрів."""
    return CFG.get("masters") or []


def has_masters():
    return bool(masters() or CFG.get("_off"))


def master_by_id(mid):
    return slots.master_by_id(CFG, mid)


def service_by_id(sid):
    return slots.service_by_id(CFG, sid)


def master_services(m):
    """{service_id: ціна} майстра. Порожньо = робить усе за базовим прайсом."""
    return m.get("services") or {}


def master_does(m, sid):
    ms = master_services(m)
    return sid in ms if ms or m.get("_own") else True


def masters_for_service(sid):
    return [m for m in masters() if master_does(m, sid) and not slots.hidden(CFG, m)]


def price_of(sid, m=None):
    """Ціна послуги: майстрова, якщо є, інакше базова з послуги."""
    if m is not None:
        p = master_services(m).get(sid)
        if p:
            return str(p)
    s = service_by_id(sid)
    return str(s.get("price", "")) if s else ""


def offered_services():
    """Послуги, які хтось реально робить."""
    out = []
    for s in CFG.get("services", []):
        if not has_masters() or masters_for_service(s["id"]):
            out.append(s)
    return out


def duration_of(sid, m=None):
    return slots.duration_of(CFG, sid, m)


def setting(key, default=None):
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?",
                           (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key, value):
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)",
                     (key, "" if value is None else str(value)))


def group_id():
    """Чат робочої групи, якщо її підключили командою /grupa."""
    raw = setting("group_id") or CFG.get("group_id") or 0
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def new_tkey():
    """Спільний ключ на всі копії одного повідомлення команді."""
    return uuid.uuid4().hex[:16]


def remember_thread(chat_id, message_id, client_chat, booking_id=None,
                    tkey=None, text=None):
    """Запам'ятати, якому клієнту належить це повідомлення в групі.

    Потрібно, щоб відповідь майстра в групі знайшла свого клієнта.
    """
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO threads(chat_id, message_id,"
                     " client_chat, booking_id, tkey, text)"
                     " VALUES(?,?,?,?,?,?)",
                     (chat_id, message_id, client_chat, booking_id, tkey, text))


def thread_client(chat_id, message_id):
    with db() as conn:
        row = conn.execute("SELECT client_chat, booking_id, tkey FROM threads"
                           " WHERE chat_id=? AND message_id=?",
                           (chat_id, message_id)).fetchone()
    if not row:
        return (None, None, None)
    return (row["client_chat"], row["booking_id"], row["tkey"])


def thread_copies(tkey):
    """Усі місця, де висить це саме повідомлення команді."""
    if not tkey:
        return []
    with db() as conn:
        rows = conn.execute("SELECT chat_id, message_id, text FROM threads"
                            " WHERE tkey=?", (tkey,)).fetchall()
    return [(r["chat_id"], r["message_id"], r["text"]) for r in rows]


_LINKS = (0.0, [])


def staff_links():
    """Працівники, які підключили особисті сповіщення (кабінет → «Сповіщення»). Кеш на 2 секунди."""
    global _LINKS
    if time.time() - _LINKS[0] > 2:
        try:
            with db() as conn:
                rows = [dict(r) for r in conn.execute(
                    "SELECT id, name, role, tg_chat, ntf FROM staff WHERE gone=0 AND tg_chat>0")]
        except sqlite3.OperationalError:
            rows = []                 # кабінетом ще не користувались
        _LINKS = (time.time(), rows)
    return _LINKS[1]


def team_chats():
    """Хто керує закладом: група, адміни з налаштувань, власник і адміністратори з кабінету."""
    gid = group_id()
    out = [gid] if gid else []
    for a in list(CFG.get("admin_ids", [])) + [s["tg_chat"] for s in staff_links() if s["role"] != "master"]:
        if a not in out:
            out.append(a)
    return out


MINE = ("new", "cancel", "move")             # про що майстер дізнається зі своїх записів


def team_for(kind="", row=None, by=""):
    """Кому саме йде ця новина. Група отримує все; людина — те, що не вимкнула; майстер — лише про свої записи."""
    who_by, person = str(by or "").replace("\u00a0", " ").strip().lower(), {}
    for s in staff_links():
        ok = kind not in (s["ntf"] or "").split() and (
            s["role"] != "master" or (kind in MINE and row is not None and row["master_id"] == s["id"]))
        if who_by and who_by == (s["name"] or "").replace("\u00a0", " ").strip().lower():
            ok = False                       # зробив сам — нагадувати про це не треба
        person[s["tg_chat"]] = person.get(s["tg_chat"], False) or ok
    gid = group_id()
    out = [gid] if gid else []
    out += [a for a in CFG.get("admin_ids", []) if a not in out and person.get(a, True)]
    return out + [c for c, ok in person.items() if ok and c not in out]


def notify(text, keyboard=None, client_chat=None, booking_id=None, kind="", row=None, by=""):
    """Одна точка, з якої команда дізнається про все: і група, і кожен особисто (за його налаштуваннями).

    Повідомлення привʼязується до клієнта — щоб на нього можна було відповісти.
    """
    sent = []
    tkey = new_tkey() if client_chat else None
    for target in team_for(kind, row, by):
        res = send(target, text, keyboard)
        if isinstance(res, dict) and res.get("message_id"):
            sent.append((target, res["message_id"]))
            if client_chat:
                remember_thread(target, res["message_id"], client_chat,
                                booking_id, tkey, text)
    return sent


def remember_pay_msg(bid, chat_id, message_id):
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO pay_msgs(booking_id, chat_id,"
                     " message_id) VALUES(?,?,?)", (bid, chat_id, message_id))


def close_pay_buttons(bid, text):
    """Прибрати кнопки підтвердження з усіх місць, де вони висять.

    Те саме прохання підтвердити оплату йде і в групу, і кожному адміну.
    Щойно хтось один вирішив — решта копій мають перестати бути кнопками,
    інакше другий майстер натискає вже спрацьоване.
    """
    with db() as conn:
        rows = conn.execute("SELECT chat_id, message_id FROM pay_msgs"
                            " WHERE booking_id=?", (bid,)).fetchall()
    for r in rows:
        call("editMessageText", chat_id=r["chat_id"], message_id=r["message_id"],
             text=text, parse_mode="HTML")
    with db() as conn:
        conn.execute("DELETE FROM pay_msgs WHERE booking_id=?", (bid,))
    return len(rows)


def pay_cfg():
    """Оплата: з кабінету, якщо там зберігали, інакше з config.json."""
    c = CFG.get("payment") or {}
    if "pay" not in (CFG.get("_rules") or {}):
        return c
    p = slots.pay_rules(CFG)
    return {"mode": "link" if p["pre"] != "off" else "off", "requisites": ways_text(), "note": c.get("note") or ""}


def ways_text():
    """Реквізити для повідомлення; номер копіюється дотиком."""
    out = []
    for w in slots.pay_ways(CFG):
        out.append("\n".join(["<b>%s</b>" % esc_html(w["t"]), "<code>%s</code>" % esc_html(w["main"])]
                             + ["%s: %s" % (k, esc_html(v)) for k, v in w["lines"] if v]))
    return "\n\n".join(out)


def has_requisites():
    """Чи є куди платити: посилання, картка або текст реквізитів."""
    c = pay_cfg()
    return bool((c.get("link") or "").strip() or (c.get("card") or "").strip()
                or (c.get("requisites") or "").strip())


def pay_mode():
    """off — вимкнено, link — посилання чи реквізити, invoice — Telegram Payments."""
    mode = (pay_cfg().get("mode") or "off").strip().lower()
    if mode == "invoice" and not pay_cfg().get("provider_token"):
        return "off"
    if mode == "link" and not (pay_cfg().get("link") or pay_cfg().get("card")
                               or pay_cfg().get("requisites")):
        return "off"
    return mode if mode in ("link", "invoice") else "off"


def parse_money(text):
    """«від 9 000 ₴» -> 9000. Повертає 0, якщо цифр нема.

    Ціну в config.json пишуть руками, тож вона буває і числом (600),
    і рядком («600 ₴»). Приймаємо обидва: інакше бот падає саме на
    розрахунку передоплати.
    """
    if isinstance(text, (int, float)):
        return int(text)
    digits = re.sub(r"[^\d]", "", (text or "").replace("\u00a0", ""))
    try:
        return int(digits)
    except ValueError:
        return 0


def deposit_for(d):
    """Скільки просити передоплати за цей запис, у гривнях."""
    if "pay" in (CFG.get("_rules") or {}):
        with db() as conn:
            n = now().isoformat(timespec="minutes")
            seen, missed = slots.visits_of(conn, d.get("phone"), n), slots.missed_of(conn, d.get("phone"), n)
        d["missed"] = missed >= slots.MISS_MAX
        return slots.deposit_of(CFG, d.get("price"), seen, missed)
    dep = pay_cfg().get("deposit") or {}
    if dep.get("type") == "percent":
        base = parse_money(d.get("price"))
        if base:
            raw = base * float(dep.get("value") or 0) / 100.0
            step = int(dep.get("round_to") or 50)
            return max(step, int(round(raw / step) * step))
    try:
        return int(dep.get("amount") or 0)
    except (TypeError, ValueError):
        return 0


def money(n):
    return "{:,}".format(int(n)).replace(",", "\u00a0") + " ₴"


def norm_phone(phone):
    """Останні 9 цифр — щоб +380 67 і 067 були тим самим номером."""
    digits = re.sub(r"[^\d]", "", phone or "")
    return digits[-9:] if len(digits) >= 9 else digits


def last_visit(chat_id=None, phone=None):
    """Останній запис цієї людини, якщо вона вже у нас була."""
    with db() as conn:
        if chat_id:
            return conn.execute(
                "SELECT * FROM bookings WHERE chat_id=? AND status!='cancelled'"
                " ORDER BY id DESC LIMIT 1", (chat_id,)).fetchone()
        tail = norm_phone(phone)
        if len(tail) < 9:
            return None
        return conn.execute(
            "SELECT * FROM bookings WHERE status!='cancelled'"
            " AND REPLACE(REPLACE(REPLACE(REPLACE(phone,' ',''),'-',''),"
            "'(',''),')','') LIKE ? ORDER BY id DESC LIMIT 1",
            ("%" + tail,)).fetchone()


def apply_discount(d):
    """Знижка постійного клієнта — за номером, на який записують. Правила ті самі, що на сайті й у кабінеті."""
    price = d.get("price_full") or d.get("price")
    with db() as conn:
        d.update(slots.loyal_price(CFG, conn, price, d.get("phone"), now().isoformat(timespec="minutes")))


def human_duration(minutes):
    """90 -> «1 год 30 хв», 60 -> «1 год», 30 -> «30 хв»."""
    m = int(minutes or 0)
    if m <= 0:
        return ""
    if m < 60:
        return "%d хв" % m
    h, rest = divmod(m, 60)
    return "%d год" % h if not rest else "%d год %d хв" % (h, rest)


def schedule_of(m):
    """Графік майстра, з відкотом до загального графіка закладу."""
    return slots.schedule_of(CFG, m)


def schedule_text(m):
    days, start, end, off = schedule_of(m)
    if len(days) == 7:
        d = "Щодня"
    else:
        d = ", ".join(WEEKDAYS[i] for i in sorted(days))
    t = "%s %s—%s" % (d, start, end)
    if off:
        t += "\nВихідні: " + ", ".join(pretty_date(x) for x in sorted(off))
    return t


# --------------------------------------------------------------------------
# Telegram API
# --------------------------------------------------------------------------

# Пул з'єднань із Telegram.
#
# Кожне натискання обробляє окремий потік, який живе секунду-дві. Тримати
# з'єднання всередині потоку марно: воно вмирає разом із ним, і кожен клік
# знову платить за TLS-рукостискання. Тому з'єднання лежать у спільній
# скриньці: потік бере вільне, користується і кладе назад.
#
# Спільний SSL-контекст на всі з'єднання — тоді навіть нове рукостискання
# відновлює сеанс замість повного обміну ключами.
_ssl_ctx = ssl.create_default_context()
_pool = []
_pool_lock = threading.Lock()
POOL_MAX = 6
POOL_WARM = 3          # скільки з'єднань тримати готовими заздалегідь
POOL_IDLE_MAX = 40     # через стільки секунд простою з'єднання вважаємо мертвим
CONNECT_TIMEOUT = 8    # скільки чекати на саме під'єднання до адреси


def net_addresses(host, port):
    """Адреси вузла, IPv4 першими.

    Якщо в сервера зламаний маршрут IPv6, система пробує його першим і
    висить ~25 секунд, перш ніж узяти IPv4. Саме стільки чекав другий бот
    при старті. Пробуємо IPv4 одразу, IPv6 лишаємо запасним.
    """
    try:
        info = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except socket.gaierror:
        return []
    v4 = [a for a in info if a[0] == socket.AF_INET]
    v6 = [a for a in info if a[0] != socket.AF_INET]
    return v4 + v6


class Conn(http.client.HTTPSConnection):
    """HTTPS-з'єднання, яке не застрягає на зламаному маршруті."""

    def connect(self):
        last = None
        for family, stype, proto, _canon, addr in net_addresses(self.host,
                                                                self.port):
            sock = socket.socket(family, stype, proto)
            sock.settimeout(CONNECT_TIMEOUT)
            try:
                sock.connect(addr)
            except Exception as e:
                last = e
                try:
                    sock.close()
                except Exception:
                    pass
                continue
            sock.settimeout(self.timeout)
            self.sock = _ssl_ctx.wrap_socket(sock, server_hostname=self.host)
            return
        raise last or OSError("не вдалося під'єднатися до %s" % self.host)


def net_prewarm():
    """Відкрити кілька з'єднань заздалегідь.

    Довге опитування постійно тримає одне з'єднання зайнятим, тож перше
    натискання клієнта інакше завжди застає скриньку порожньою і платить
    за рукостискання саме тоді, коли на нього дивляться.
    """
    made, spent = 0, []
    for _ in range(POOL_WARM):
        c = Conn(API_HOST, timeout=25, context=_ssl_ctx)
        t0 = time.time()
        try:
            c.connect()
        except Exception as e:
            print("Не вдалося підготувати з'єднання: %s" % e, file=sys.stderr)
            break
        spent.append(time.time() - t0)
        net_give(c)
        made += 1
    if made:
        print("Готових з'єднань: %d, відкрились за %s с. "
              "Перше натискання не чекатиме."
              % (made, ", ".join("%.1f" % x for x in spent)))


def net_take(timeout):
    """Взяти вільне з'єднання зі скриньки або відкрити нове.

    Telegram закриває з'єднання, яке простояло без діла. Тому у скриньці
    тримаємо ще й час повернення: усе, що лежить довше за POOL_IDLE_MAX,
    вважаємо мертвим і не чіпаємо — інакше перше натискання після паузи
    дістає труп і виклик падає.

    Другим значенням повертає, чи довелось відкривати: саме відкриття
    коштує дорого, і в лозі треба бачити, за що заплачено.
    """
    c, stale = None, []
    deadline = time.time() - POOL_IDLE_MAX
    with _pool_lock:
        while _pool:
            cand, when = _pool.pop()
            if when < deadline:
                stale.append(cand)
                continue
            c = cand
            break
    for dead in stale:
        net_close(dead)
    if c is None:
        return Conn(API_HOST, timeout=timeout, context=_ssl_ctx), True
    sock = getattr(c, "sock", None)
    if sock is not None:
        try:
            sock.settimeout(timeout)
        except Exception:
            pass
    return c, False


def net_give(c):
    """Повернути робоче з'єднання у скриньку, запам'ятавши час."""
    with _pool_lock:
        if len(_pool) < POOL_MAX:
            _pool.append((c, time.time()))
            return
    net_close(c)


def net_close(c):
    try:
        c.close()
    except Exception:
        pass


def net_drop():
    """Закрити всі з'єднання — після збою мережі починаємо з чистого."""
    with _pool_lock:
        old, _pool[:] = list(_pool), []
    for c, _when in old:
        net_close(c)


def cur_sym():
    return slots.biz_rules(CFG)["cur"]


def call(method, _timeout=25, **params):
    """Запит до Telegram. Одна тиха спроба перез'єднатись: з'єднання зі
    скриньки могло протухнути, і це нормальна подія, а не помилка."""
    if not CFG["token"]:                     # заклад без бота: записи й таблиця працюють, писати нікуди
        return None
    path = "/bot%s/%s" % (CFG["token"], method)
    body = json.dumps(params)
    if cur_sym() != "₴":                      # валюта закладу: у базі ціни зі знаком ₴
        body = body.replace("\\u20b4", json.dumps(cur_sym())[1:-1])
    body = body.encode("utf-8")
    headers = {"Content-Type": "application/json", "Connection": "keep-alive"}
    return net_request(method, path, body, headers, _timeout)


SLOW_SECONDS = 3.0


POLL_ERR = ""                                 # чому Telegram не віддає оновлення: key, busy, net


def net_request(method, path, body, headers, timeout):
    last = None
    # Обрив на з'єднанні зі скриньки — не збій, а природна смерть простою.
    # Він безкоштовний (падає миттєво), тож ліміту спроб не витрачає;
    # рахуємо лише спроби на свіжовідкритих з'єднаннях.
    fresh_tries, guard = 0, 0
    while fresh_tries < 2 and guard < POOL_MAX + 3:
        guard += 1
        started = time.time()
        c, fresh = net_take(timeout)
        if fresh:
            fresh_tries += 1
        try:
            c.request("POST", path, body=body, headers=headers)
            r = c.getresponse()
            raw = r.read()
            status = r.status
        except Exception as e:
            last = e
            net_close(c)
            if fresh:
                print("Обрив на %s через %.1f с (нове з'єднання): %s"
                      % (method, time.time() - started, e), file=sys.stderr)
            continue
        net_give(c)
        spent = time.time() - started
        if spent > SLOW_SECONDS and method != "getUpdates":
            print("ПОВІЛЬНО: %s %.1f с (%s з'єднання)"
                  % (method, spent, "нове" if fresh else "готове"),
                  file=sys.stderr)
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            print("Непрочитна відповідь на %s" % method, file=sys.stderr)
            return None
        if status != 200 or not data.get("ok"):
            if method in ("getUpdates", "getMe"):
                global POLL_ERR
                POLL_ERR = {401: "key", 404: "key", 409: "busy"}.get(status, "net")
            print("HTTP %s на %s: %s" % (status, method,
                                         data.get("description")), file=sys.stderr)
            return None
        return data.get("result")
    print("Мережа (%s): %s" % (method, last), file=sys.stderr)
    return None


def send(chat_id, text, keyboard=None, remove_keyboard=False, reply_to=None):
    params = {"chat_id": chat_id, "text": text,
              "parse_mode": "HTML", "disable_web_page_preview": True}
    if reply_to:
        params["reply_to_message_id"] = reply_to
        params["allow_sending_without_reply"] = True
    if keyboard is not None:
        params["reply_markup"] = keyboard
    elif remove_keyboard:
        params["reply_markup"] = {"remove_keyboard": True}
    return call("sendMessage", **params)


def edit(chat_id, message_id, text, keyboard=None):
    params = {"chat_id": chat_id, "message_id": message_id,
              "text": text, "parse_mode": "HTML"}
    if keyboard is not None:
        params["reply_markup"] = keyboard
    return call("editMessageText", **params)


def inline(rows):
    return {"inline_keyboard": rows}


def btn(text, data):
    return {"text": text, "callback_data": data}


def lnk(text, url):
    """Кнопка, яка відкриває зовнішню адресу."""
    return {"text": text, "url": url}


def wapp(text, url):
    """Кнопка, яка відкриває сторінку просто в Telegram, поверх чату."""
    return {"text": text, "web_app": {"url": url}}


# --------------------------------------------------------------------------
# База
# --------------------------------------------------------------------------

@contextmanager
def db():
    """З'єднання з базою на один блок `with`.

    Раніше тут повертався сам sqlite3.Connection. Його `with` фіксує
    транзакцію, але файл НЕ закриває — дескриптори течуть із кожного
    натискання і з кожного тіку нагадувань. Через кілька годин connect()
    падає, виняток ковтається, і бот просто перестає відповідати.
    Тепер закриваємо явно, а busy_timeout дає потокам дочекатись
    одне одного замість помилки «database is locked».
    """
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=20000")
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()


def init_db():
    with db() as conn:
        # WAL: один потік пише, інші читають без очікування.
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""CREATE TABLE IF NOT EXISTS bookings(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER, username TEXT,
            service TEXT, slot TEXT,
            name TEXT, phone TEXT, comment TEXT,
            status TEXT DEFAULT 'new',
            created TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS state(
            chat_id INTEGER PRIMARY KEY,
            step TEXT, data TEXT, updated TEXT)""")
        conn.execute("""CREATE INDEX IF NOT EXISTS i_slot ON bookings(slot)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS reminders(
            booking_id INTEGER, minutes INTEGER, sent_at TEXT,
            PRIMARY KEY (booking_id, minutes))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS winback(
            chat_id INTEGER PRIMARY KEY, sent_at TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS optout(
            chat_id INTEGER PRIMARY KEY, since TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS pay_msgs(
            booking_id INTEGER, chat_id INTEGER, message_id INTEGER,
            PRIMARY KEY(chat_id, message_id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS outbox(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            payload TEXT, tries INTEGER DEFAULT 0, created TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS settings(
            key TEXT PRIMARY KEY, value TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS threads(
            chat_id INTEGER, message_id INTEGER, client_chat INTEGER,
            booking_id INTEGER, tkey TEXT, text TEXT,
            PRIMARY KEY(chat_id, message_id))""")
        have = {r["name"] for r in conn.execute("PRAGMA table_info(threads)")}
        for col in ("tkey", "text"):
            if col not in have:
                conn.execute("ALTER TABLE threads ADD COLUMN %s TEXT" % col)
        conn.execute("""CREATE TABLE IF NOT EXISTS photos(
            key TEXT PRIMARY KEY, file_id TEXT)""")
        # Доповнення старих баз: нові колонки під майстрів.
        have = {r["name"] for r in conn.execute("PRAGMA table_info(bookings)")}
        for col in ("master_id", "master_name", "price"):
            if col not in have:
                conn.execute("ALTER TABLE bookings ADD COLUMN %s TEXT" % col)
        if "minutes" not in have:
            conn.execute("ALTER TABLE bookings ADD COLUMN minutes INTEGER")
        for col, decl in (("paid", "INTEGER DEFAULT 0"), ("deposit", "INTEGER"),
                          ("discount", "INTEGER DEFAULT 0"), ("price_full", "TEXT"),
                          ("pay_said", "TEXT"), ("pay_till", "TEXT"), ("pay_key", "TEXT"), ("refund", "INTEGER DEFAULT 0"),
                          ("source", "TEXT"), ("announced", "INTEGER DEFAULT 1"),
                          ("claim", "TEXT"),
                          ("paid_at", "TEXT"), ("pay_mode", "TEXT"),
                          ("rating", "INTEGER"), ("rating_text", "TEXT"),
                          ("asked_at", "TEXT"), ("miss", "INTEGER DEFAULT 0"), ("rated_at", "TEXT"),
                          ("text_hide", "INTEGER DEFAULT 0"), ("sure", "INTEGER DEFAULT 0"), ("rec", "TEXT"), ("rec_ask", "TEXT")):
            if col not in have:
                conn.execute("ALTER TABLE bookings ADD COLUMN %s %s" % (col, decl))


def get_state(chat_id):
    with db() as conn:
        row = conn.execute("SELECT step, data FROM state WHERE chat_id=?",
                           (chat_id,)).fetchone()
    if not row:
        return "menu", {}
    try:
        return row["step"], json.loads(row["data"] or "{}")
    except Exception:
        return "menu", {}


def set_state(chat_id, step, data):
    with db() as conn:
        conn.execute(
            "INSERT INTO state(chat_id, step, data, updated) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id) DO UPDATE SET step=excluded.step, "
            "data=excluded.data, updated=excluded.updated",
            (chat_id, step, json.dumps(data, ensure_ascii=False),
             now().isoformat(timespec="seconds")))


def clear_state(chat_id):
    with db() as conn:
        conn.execute("DELETE FROM state WHERE chat_id=?", (chat_id,))


def occupied(master_id):
    """Зайнятий час майстра від сьогодні: {день: [(з, до)]} у хвилинах."""
    with db() as conn:
        rows = conn.execute(
            "SELECT id, slot, minutes, master_id FROM bookings WHERE slot >= ? AND status!='cancelled' "
            "AND IFNULL(master_id,'')=?", (now().date().isoformat(), master_id or "")).fetchall()
    return slots.busy_of(rows, CFG).get(master_id or "", {})


def kab_mod():
    """Модуль кабінету (база клієнтів). Без нього бот працює як раніше."""
    try:
        import kab
        return kab
    except ImportError:
        return None


def save_booking(d, chat_id, username, tg_name=""):
    kab = kab_mod()
    with db() as conn:
        # картка клієнта: нового створюємо, відомому лишаємо імʼя з бази
        if kab:
            mine = d.get("for") != "other"
            base = kab.client_touch(conn, d.get("name"), d.get("phone"),
                                    username if mine else "", chat_id if mine else 0,
                                    "bot", now().isoformat(timespec="seconds"),
                                    tg_name if mine else "")
            if base:
                d["comment"] = kab.name_note(d.get("name"), base, d.get("comment"), d.get("for") == "self")
                d["name"] = base
        cur = conn.execute(
            "INSERT INTO bookings(chat_id, username, service, slot, name, phone,"
            " comment, created, master_id, master_name, price, minutes,"
            " discount, price_full, announced) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
            (chat_id, username, d.get("service_name"), d.get("slot"),
             d.get("name"), d.get("phone"), d.get("comment"),
             now().isoformat(timespec="seconds"),
             d.get("master_id", ""), d.get("master_name", ""),
             d.get("price", ""), d.get("minutes") or slots.default_minutes(CFG),
             d.get("discount") or 0, d.get("price_full") or ""))
        return cur.lastrowid


# --------------------------------------------------------------------------
# Вільний час
# --------------------------------------------------------------------------

def pretty_date(iso_date):
    try:
        d = datetime.fromisoformat(iso_date)
    except Exception:
        return iso_date
    return "%d %s" % (d.day, MONTHS[d.month - 1])


def pretty_slot(iso):
    try:
        d = datetime.fromisoformat(iso)
    except Exception:
        return iso
    return "%d %s, %s" % (d.day, MONTHS[d.month - 1], d.strftime("%H:%M"))


def free_times(iso_date, master_id, sid, busy=None, lead=None):
    """Вільні початки для послуги sid у майстра master_id на дату."""
    if busy is None:
        busy = occupied(master_id)
    return slots.free_times(CFG, iso_date, master_by_id(master_id) if master_id
                            else None, sid, busy, now(), tz(), lead)


def open_days(master_id, sid):
    out = []
    today = now().date()
    busy = occupied(master_id)               # один запит у базу на весь список днів
    for i in range(int(CFG.get("days_ahead", 7)) + 1):
        day = today + timedelta(days=i)
        iso = day.isoformat()
        if not free_times(iso, master_id, sid, busy):
            continue
        label = "%s, %d %s" % (WEEKDAYS[day.weekday()], day.day, MONTHS[day.month - 1])
        if i == 0:
            label = "Сьогодні, " + label
        elif i == 1:
            label = "Завтра, " + label
        out.append((iso, label))
        if len(out) >= 6:
            break
    return out


# --------------------------------------------------------------------------
# Фото майстрів
# --------------------------------------------------------------------------

def photo_of(m):
    """('url', адреса) | ('file', шлях) | None.

    Береться поле "photo" майстра. Якщо його нема, бот шукає файл
    photos/<id>.jpg (або .png/.jpeg/.webp) у теці клієнта.
    """
    val = (m.get("photo") or "").strip()
    if val:
        if val.startswith("http://") or val.startswith("https://"):
            return ("url", val)
        path = val if os.path.isabs(val) else os.path.join(HERE, val)
        return ("file", path) if os.path.exists(path) else None
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        path = os.path.join(HERE, "photos", m["id"] + ext)
        if os.path.exists(path):
            return ("file", path)
    return None


def photo_list(m):
    """Усі картинки майстра: портрет, далі аркуш робіт.

    Береться список "photos", інакше одиночне "photo", інакше файли
    photos/<id>.jpg і photos/<id>_roboty.jpg у теці клієнта.
    """
    out = []
    vals = m.get("photos")
    if isinstance(vals, str):
        vals = [vals]
    if not vals:
        vals = [m.get("photo")] if m.get("photo") else []
    if vals:
        for v in vals:
            v = (v or "").strip()
            if not v:
                continue
            if v.startswith("http://") or v.startswith("https://"):
                out.append(("url", v))
            else:
                path = v if os.path.isabs(v) else os.path.join(HERE, v)
                if os.path.exists(path):
                    out.append(("file", path))
        return out
    for suffix in ("", "_roboty"):
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            path = os.path.join(HERE, "photos", m["id"] + suffix + ext)
            if os.path.exists(path):
                out.append(("file", path))
                break
    return out


def photo_key(kind, value):
    """Ключ кешу = сам файл, а не місце, де його показують.

    Раніше ключ містив назву екрана й номер у ряду, тож одне фото
    вивантажувалось заново для кожного екрана. Telegram віддає file_id
    на вміст — отже і ключ має залежати тільки від вмісту. Час зміни
    у ключі робить так, що замінене фото підхопиться саме.
    """
    if kind == "url":
        return "u|" + value
    try:
        return "f|%s|%d" % (value, int(os.path.getmtime(value)))
    except OSError:
        return "f|" + value


def cached_file_id(key):
    with db() as conn:
        row = conn.execute("SELECT file_id FROM photos WHERE key=?", (key,)).fetchone()
    return row["file_id"] if row else None


def remember_file_id(key, file_id):
    if not file_id:
        return
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO photos(key, file_id) VALUES(?,?)",
                     (key, file_id))


def multipart(method, fields, files):
    """POST multipart/form-data вручну, без бібліотек.
    files: {імʼя_поля: (назва_файлу, байти)}"""
    boundary = "----b" + os.urandom(12).hex()
    parts = []
    for k, v in fields.items():
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n'
                      % (boundary, k, str(v).replace("₴", cur_sym()))).encode("utf-8"))
    for field, (fname, blob) in files.items():
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"; '
                      'filename="%s"\r\nContent-Type: application/octet-stream\r\n\r\n'
                      % (boundary, field, fname)).encode("utf-8"))
        parts.append(blob)
        parts.append(b"\r\n")
    parts.append(("--%s--\r\n" % boundary).encode("utf-8"))
    body = b"".join(parts)
    if not CFG["token"]:
        return None
    path = "/bot%s/%s" % (CFG["token"], method)
    headers = {"Content-Type": "multipart/form-data; boundary=%s" % boundary,
               "Content-Length": str(len(body)), "Connection": "keep-alive"}
    return net_request(method, path, body, headers, 120)


def read_file(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except Exception as e:
        print("Файл %s: %s" % (path, e), file=sys.stderr)
        return None


def upload_photo(chat_id, path, caption, keyboard):
    blob = read_file(path)
    if blob is None:
        return None
    fields = {"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML"}
    if keyboard is not None:
        fields["reply_markup"] = json.dumps(keyboard, ensure_ascii=False)
    return multipart("sendPhoto", fields,
                     {"photo": (os.path.basename(path), blob)})


def send_album(chat_id, key_id, refs, caption=None):
    """Кілька фото одним повідомленням. Кнопки до альбому Telegram не чіпляє,
    тому вони йдуть окремо — це обмеження API, не вибір бота."""
    media, files = [], {}
    for i, (kind, value) in enumerate(refs):
        key = photo_key(kind, value)
        fid = cached_file_id(key)
        if fid:
            src = fid
        elif kind == "url":
            src = value
        else:
            blob = read_file(value)
            if blob is None:
                continue
            field = "f%d" % i
            files[field] = (os.path.basename(value), blob)
            src = "attach://" + field
        item = {"type": "photo", "media": src}
        if i == 0 and caption:
            item["caption"] = caption
            item["parse_mode"] = "HTML"
        media.append(item)

    if not media:
        return None
    fields = {"chat_id": str(chat_id),
              "media": json.dumps(media, ensure_ascii=False)}
    res = multipart("sendMediaGroup", fields, files) if files else \
        call("sendMediaGroup", chat_id=chat_id, media=media)
    if not res:
        return None
    # запамʼятовуємо номери, щоб удруге не вивантажувати
    if not isinstance(res, list):
        return res
    for i, msg in enumerate(res):
        if not isinstance(msg, dict):
            continue
        sizes = msg.get("photo") or []
        if sizes and i < len(refs):
            remember_file_id(photo_key(refs[i][0], refs[i][1]),
                             sizes[-1].get("file_id"))
    return res


def all_photo_files():
    """Усі картинки цього клієнта: обкладинка і тека photos."""
    found, seen = [], set()
    ref = cover_ref()
    if ref and ref[0] == "file":
        found.append(ref[1]); seen.add(ref[1])
    pdir = os.path.join(HERE, "photos")
    if os.path.isdir(pdir):
        for root, _dirs, names in os.walk(pdir):
            for n in sorted(names):
                if os.path.splitext(n)[1].lower() in (".jpg", ".jpeg", ".png", ".webp"):
                    p = os.path.join(root, n)
                    if p not in seen:
                        found.append(p); seen.add(p)
    return found


def warm_photos():
    """Вивантажити всі фото один раз при старті й запам'ятати їхні номери.

    Інакше перший клієнт, який відкриє майстрів, чекає на вивантаження
    кількох мегабайтів — а якщо мережа смикнеться, не дочекається взагалі
    й наступний чекатиме знову. Тут ми платимо цю ціну самі, до клієнтів:
    шлемо фото адміну й одразу прибираємо повідомлення.
    """
    net_prewarm()
    admin = (CFG.get("admin_ids") or [None])[0]
    files = all_photo_files()
    todo = [p for p in files if not cached_file_id(photo_key("file", p))]
    if not files:
        return
    if not todo:
        print("Фото готові: %d, вивантажувати нічого." % len(files))
        return
    if not admin:
        print("Фото не прогріті (%d): нема admin_ids у config.json — "
              "перший клієнт чекатиме на вивантаження." % len(todo),
              file=sys.stderr)
        return

    done = 0
    for path in todo:
        blob = read_file(path)
        if blob is None:
            continue
        res = multipart("sendPhoto", {"chat_id": str(admin),
                                      "disable_notification": "true"},
                        {"photo": (os.path.basename(path), blob)})
        if not isinstance(res, dict):
            continue
        sizes = res.get("photo") or []
        if sizes:
            remember_file_id(photo_key("file", path), sizes[-1].get("file_id"))
            done += 1
        if res.get("message_id"):
            call("deleteMessage", chat_id=admin, message_id=res["message_id"])
    print("Прогріто фото: %d з %d. Клієнти не чекатимуть на вивантаження."
          % (done, len(todo)))


def cover_ref():
    """Обкладинка бота: поле "cover" або файл cover.jpg у теці клієнта."""
    val = (CFG.get("cover") or "").strip()
    if val:
        if val.startswith("http://") or val.startswith("https://"):
            return ("url", val)
        path = val if os.path.isabs(val) else os.path.join(HERE, val)
        return ("file", path) if os.path.exists(path) else None
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        path = os.path.join(HERE, "cover" + ext)
        if os.path.exists(path):
            return ("file", path)
    return None


def send_photo(chat_id, m, caption, keyboard=None):
    refs = photo_list(m)
    return send_image(chat_id, m["id"], refs[0] if refs else None, caption, keyboard)


def send_image(chat_id, key_id, ref, caption, keyboard=None):
    """Картинка з підписом. Завантажений файл кешується по file_id, тому
    вдруге він не вивантажується, а відправляється миттєво. Якщо картинки
    нема або Telegram її не прийняв — іде звичайний текст."""
    if not ref:
        return send(chat_id, caption, keyboard)
    kind, value = ref
    key = photo_key(kind, value)

    fid = cached_file_id(key)
    if fid:
        res = call("sendPhoto", chat_id=chat_id, photo=fid, caption=caption,
                   parse_mode="HTML", reply_markup=keyboard)
        if res:
            return res

    if kind == "url":
        res = call("sendPhoto", chat_id=chat_id, photo=value, caption=caption,
                   parse_mode="HTML", reply_markup=keyboard)
    else:
        res = upload_photo(chat_id, value, caption, keyboard)

    if not res:
        return send(chat_id, caption, keyboard)
    sizes = res.get("photo") or []
    if sizes:
        remember_file_id(key, sizes[-1].get("file_id"))
    return res


def show(chat_id, message_id, text, keyboard=None):
    """Перемалювати поточне повідомлення, а якщо його нема — надіслати нове.
    Повідомлення з фото перемалювати як текст не можна, тому в таких
    випадках message_id не передається і бот шле нове."""
    if message_id:
        return edit(chat_id, message_id, text, keyboard)
    return send(chat_id, text, keyboard)


# --------------------------------------------------------------------------
# Вигрузка в Google Таблицю
#
# Писати в таблицю напряму бот не може: для цього потрібні бібліотеки Google
# і ключі сервісного акаунта, а бот навмисно тримається на чистому Python.
# Тому в самій таблиці клієнта живе маленький скрипт, а бот шле йому рядок.
# Якщо таблиця недоступна — рядок лягає в чергу і піде наступного разу,
# тож жоден запис не губиться.
# --------------------------------------------------------------------------

def sheet_url():
    return (CFG.get("sheet_webhook") or "").strip()


def stamp_parts(value):
    """2026-11-22T16:01:12+02:00 -> ("22.11.2026", "16:01")

    У таблиці дата й час стоять окремими стовпцями: так їх можна
    сортувати й фільтрувати за днями, а не читати машинний рядок.
    """
    d = parse_dt(value)
    if d is None:
        return ("", "")
    return ("%02d.%02d.%d" % (d.day, d.month, d.year),
            "%02d:%02d" % (d.hour, d.minute))


def due_amount(row):
    """Скільки клієнт довносить на місці: вартість мінус передоплата.

    Ціна може бути записана словами («від 9 000 ₴»), тому беремо з неї
    число. Якщо ціни нема — лишаємо порожнім, щоб у таблиці не з'явився
    вигаданий нуль.
    """
    base = parse_money(row["price"])
    if not base:
        return ""
    return max(0, base - int(row["deposit"] or 0))


def sheet_payload(row, event):
    made_d, made_t = stamp_parts(row["created"])
    slot_d, slot_t = stamp_parts(row["slot"])
    paid_d, paid_t = stamp_parts(row["paid_at"])
    return {"secret": CFG.get("sheet_secret", ""),
            "event": event,
            "id": row["id"],
            "created_date": made_d,
            "created_time": made_t,
            "status": row["status"],
            "service": row["service"],
            "master": row["master_name"] or "",
            "slot_date": slot_d,
            "slot_time": slot_t,
            "name": row["name"],
            "phone": row["phone"],
            "username": row["username"] or "",
            "price": row["price"] or "",
            "discount": ("−%d%%" % row["discount"]) if (
                "discount" in row.keys() and row["discount"]) else "",
            "deposit": row["deposit"] or 0,
            "due": due_amount(row),
            "paid": int(row["paid"] or 0),
            "paid_date": paid_d,
            "paid_time": paid_t,
            "comment": row["comment"] or "",
            "rating": row["rating"] or "",
            # Старі назви полів: якщо в таблиці ще не оновлений скрипт,
            # він заповнить свої стовпці, а не лишить їх порожніми.
            "created": ("%s о %s" % (made_d, made_t)).strip(" о"),
            "when": ("%s о %s" % (slot_d, slot_t)).strip(" о"),
            "paid_at": ("%s о %s" % (paid_d, paid_t)).strip(" о")}


def sheet_send(booking_id, event):
    """Поставити запис у чергу на вигрузку і спробувати відправити зараз."""
    if not sheet_url():
        return
    row = booking_of(booking_id)
    if not row:
        return
    body = json.dumps(sheet_payload(row, event), ensure_ascii=False)
    with db() as conn:
        conn.execute("INSERT INTO outbox(payload, created) VALUES(?,?)",
                     (body, now().isoformat(timespec="seconds")))
    threading.Thread(target=sheet_flush, daemon=True).start()


def sheet_post(body):
    """Надіслати рядок у таблицю і переконатись, що його справді взяли.

    Раніше тут перевірявся лише код відповіді — і це було небезпечно.
    Коли в розгортанні стоїть доступ «Тільки я», Google мовчки веде на
    сторінку входу й віддає 200. Бот рахував це за успіх і викидав рядок
    із черги. Запис зникав, і ніде жодної помилки. Тепер успіхом
    вважається лише відповідь самого скрипта.
    """
    req = urllib.request.Request(
        sheet_url(), data=body.encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as r:
        raw = r.read().decode("utf-8", "replace")
        landed = r.geturl()

    if "accounts.google.com" in landed or raw.lstrip()[:1] == "<":
        raise OSError("скрипт вимагає входу в Google — у розгортанні "
                      "стоїть доступ «Тільки я» замість «Будь-хто»")
    try:
        data = json.loads(raw)
    except ValueError:
        raise OSError("незрозуміла відповідь таблиці: %s" % raw[:120])
    if not data.get("ok"):
        reason = data.get("error") or "без пояснення"
        if "secret" in str(reason):
            reason = "ключ у скрипті не збігається з sheet_secret у config.json"
        raise OSError("таблиця відмовила: %s" % reason)
    return True


_sheet_lock = threading.Lock()


def sheet_flush(limit=25):
    """Відправити все, що чекає в черзі. Порядок зберігаємо."""
    if not sheet_url() or not _sheet_lock.acquire(blocking=False):
        return 0
    try:
        with db() as conn:
            rows = conn.execute("SELECT id, payload, tries FROM outbox"
                                " ORDER BY id LIMIT ?", (limit,)).fetchall()
        done = 0
        for r in rows:
            try:
                sheet_post(r["payload"])
            except Exception as e:
                with db() as conn:
                    conn.execute("UPDATE outbox SET tries=tries+1 WHERE id=?",
                                 (r["id"],))
                if r["tries"] == 0:
                    print("Таблиця недоступна, рядок чекає в черзі: %s" % e,
                          file=sys.stderr)
                break
            with db() as conn:
                conn.execute("DELETE FROM outbox WHERE id=?", (r["id"],))
            done += 1
        return done
    finally:
        _sheet_lock.release()


# --------------------------------------------------------------------------
# Екрани
# --------------------------------------------------------------------------

def hello_again(chat_id):
    """Особисте привітання тому, хто вже у нас був.

    Людина не має щоразу відчувати себе новою: бот памʼятає імʼя,
    останній візит і те, що на наступний у неї є знижка.
    """
    row = last_visit(chat_id=chat_id)
    if not row or not row["name"]:
        return ""
    first = (row["name"] or "").split()[0]
    with db() as conn:
        n = slots.visits_of(conn, row["phone"], now().isoformat(timespec="minutes"))
    out = ["<b>З поверненням, %s.</b>" % first]
    was = "Минулого разу: %s" % (row["service"] or "візит")
    if row["master_name"]:
        was += " у %s" % row["master_name"]
    was += ", %s." % pretty_date((row["slot"] or "")[:10])
    out.append(was if n < 2 else was + " Це буде візит №%d." % (n + 1))
    pct = slots.loy_pct(CFG, n)
    if pct:
        out.append("Ваша знижка — %d%%, порахую її на цей запис." % pct)
    return "\n".join(out)


def screen_menu(chat_id, message_id=None, cover=False):
    clear_state(chat_id)
    text = CFG.get("greeting") or ("<b>%s</b>\nОберіть, що вас цікавить."
                                   % CFG.get("business", "Вітаємо"))
    if cover:
        back = hello_again(chat_id)
        if back:
            text = back + "\n\n" + text
    rows = []
    mine = active_booking(chat_id)
    if mine:
        rows.append([btn("Мій запис і оплата" if mine["deposit"] else "Мій запис",
                         "act:mybooking")])
    rows += [[btn("Записатися", "act:book")]]
    fb = free_button()
    if fb:
        rows.append([fb])
    rows.append([btn("Послуги та ціни", "act:prices")])
    if has_masters():
        rows.append([btn("Майстри", "act:masters")])
    rows.append([btn("Поставити запитання", "act:ask")])
    rows.append([btn("Контакти", "act:contacts")])
    # Обкладинка показується на старті. При поверненні в меню кнопкою її не
    # шлемо: картинка під кожним «назад» перетворюється на спам.
    if cover and not message_id:
        ref = cover_ref()
        if ref and len(text) <= 1000:
            send_image(chat_id, "cover", ref, text, inline(rows))
            return
    if message_id:
        show(chat_id, message_id, text, inline(rows))
    else:
        send(chat_id, text, inline(rows))


def screen_services(chat_id, message_id):
    rows = []
    for s in offered_services():
        label = s["name"]
        d = human_duration(duration_of(s["id"]))
        if d:
            label += " · ~" + d
        if not has_masters():
            p = price_of(s["id"])
            if p:
                label += " — " + p
        rows.append([btn(label, "svc:" + s["id"])])
    rows.append([btn("← Назад", "act:menu")])
    note = CFG.get("time_note") or "Час орієнтовний — точніше скаже майстер."
    show(chat_id, message_id, "Оберіть послугу:\n<i>%s</i>" % note, inline(rows))


def screen_masters_for_service(chat_id, message_id, d):
    sid = d["service_id"]
    ms = masters_for_service(sid)
    if not ms:
        screen_services(chat_id, message_id)
        return
    rows = []
    for m in ms:
        p = price_of(sid, m)
        label = slots.title(CFG, m)
        if m.get("role"):
            label += " · " + m["role"]
        if p:
            label += " — " + p
        rows.append([btn(label, "mst:" + m["id"])])
    rows.append([btn("← Інша послуга", "act:book")])
    show(chat_id, message_id,
         "<b>%s</b>\nДо кого записати?" % d.get("service_name", ""),
         inline(rows))


def month_bounds():
    """Перший і останній день, у межах яких взагалі можна записатись."""
    today = now().date()
    return today, today + timedelta(days=int(CFG.get("days_ahead", 30)))


def shift_month(year, month, delta):
    m = month - 1 + delta
    return year + m // 12, m % 12 + 1


def screen_days(chat_id, message_id, d, ym=None):
    """Календар на місяць. Клікаються тільки дні, коли майстер справді вільний."""
    master_id = d.get("master_id", "")
    sid = d["service_id"]
    first, last = month_bounds()

    # Якщо місяць не переданий явно, беремо той, який клієнт гортав останнім.
    if not ym:
        ym = d.get("ym")
    if not ym:
        # Наприкінці місяця поточна сітка буває вже порожня: усі дні позаду,
        # а найближче вікно аж у наступному. Відкриваємо одразу той місяць,
        # де є що натиснути, щоб людина не гортала наосліп.
        free = open_days(master_id, sid)
        if free:
            ym = free[0][0][:7]
    if ym:
        year, month = int(ym[:4]), int(ym[5:7])
    else:
        year, month = first.year, first.month
    # не даємо піти в минуле чи за горизонт запису
    if (year, month) < (first.year, first.month):
        year, month = first.year, first.month
    if (year, month) > (last.year, last.month):
        year, month = last.year, last.month

    busy = occupied(master_id)
    rows = []

    prev_y, prev_m = shift_month(year, month, -1)
    next_y, next_m = shift_month(year, month, 1)
    back_ok = (prev_y, prev_m) >= (first.year, first.month)
    fwd_ok = (next_y, next_m) <= (last.year, last.month)
    # Три рівні кнопки: Telegram ділить рядок порівну, і це не обходиться.
    # Замість порожніх стрілок на бокових кнопках стоять назви сусідніх
    # місяців — так ширина стає змістом, а не витраченим місцем.
    left = ("‹ " + MONTHS_SHORT[prev_m - 1]) if back_ok else " "
    right = (MONTHS_SHORT[next_m - 1] + " ›") if fwd_ok else " "
    # Рік на кнопці лише тоді, коли він не поточний: "Грудень 2026" не влазить
    # у третину рядка й обрізається, а "Грудень" поміщається повністю.
    center = MONTHS_NOM[month - 1]
    if year != first.year:
        center += " " + str(year)
    rows.append([
        btn(left, "cal:%04d-%02d" % (prev_y, prev_m) if back_ok else "nop"),
        btn(center, "nop"),
        btn(right, "cal:%04d-%02d" % (next_y, next_m) if fwd_ok else "nop"),
    ])
    rows.append([btn(x, "nop") for x in WEEKDAYS])

    free_count = 0
    for week in calendar.Calendar(firstweekday=0).monthdayscalendar(year, month):
        row = []
        for dayn in week:
            if dayn == 0:
                row.append(btn(" ", "nop"))
                continue
            day = datetime(year, month, dayn).date()
            iso = day.isoformat()
            if day < first or day > last:
                row.append(btn("·", "nop"))
            elif free_times(iso, master_id, sid, busy):
                free_count += 1
                row.append(btn(str(dayn), "day:" + iso))
            else:
                row.append(btn("·", "nop"))
        rows.append(row)

    back = "svc:" + sid if has_masters() else "act:book"
    rows.append([btn("← Назад", back)])

    head = d.get("service_name", "")
    if d.get("master_name"):
        head += " · " + d["master_name"]
    tail = ("Оберіть день." if free_count
            else "Вільних днів цього місяця нема — гортайте далі.")
    show(chat_id, message_id, "<b>%s</b>\n%s %d — %s"
         % (head, MONTHS_NOM[month - 1], year, tail), inline(rows))


def screen_times(chat_id, message_id, d):
    times = free_times(d["day"], d.get("master_id", ""), d["service_id"])
    if not times:
        screen_days(chat_id, message_id, d)
        return
    rows, row = [], []
    for iso, label in times:
        row.append(btn(label, "time:" + iso))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([btn("← Інший день", "mst:" + d.get("master_id", "")
                     if has_masters() else "svc:" + d["service_id"])])
    show(chat_id, message_id, "Оберіть час:", inline(rows))


def named_role(m):
    """«Олег (старший барбер)» — роль у дужках, з малої літери."""
    role = (m.get("role") or "").strip()
    if not role:
        return slots.title(CFG, m)
    return "%s (%s)" % (slots.title(CFG, m), role[0].lower() + role[1:])


def screen_prices(chat_id, message_id):
    lines = ["<b>Послуги та ціни</b>", ""]
    for s in offered_services():
        sid = s["id"]
        dur = human_duration(duration_of(sid))
        head = s["name"] + (" · ~%s" % dur if dur else "")
        if has_masters():
            ms = masters_for_service(sid)
            prices = {price_of(sid, m) for m in ms}
            if len(prices) == 1:
                lines.append("<b>%s</b> — %s" % (head, prices.pop()))
            else:
                lines.append("<b>%s</b>" % head)
                for m in ms:
                    lines.append("   %s — %s" % (named_role(m), price_of(sid, m)))
        else:
            lines.append("<b>%s</b> — %s" % (head, price_of(sid)))
        if s.get("note"):
            lines.append("<i>%s</i>" % s["note"])
        lines.append("")
    note = CFG.get("time_note") or "Час орієнтовний — точніше скаже майстер."
    lines.append("<i>%s</i>" % note)
    show(chat_id, message_id, "\n".join(lines).strip(),
         inline([[btn("Записатися", "act:book")], [btn("← Назад", "act:menu")]]))


def short_schedule(m):
    days, start, end, _ = schedule_of(m)
    d = "Щодня" if len(days) == 7 else ", ".join(WEEKDAYS[i] for i in sorted(days))
    return "%s · %s—%s" % (d, start, end)


def screen_masters_list(chat_id, message_id):
    """Один екран зі списком кнопок. Фото показується в картці майстра:
    вставити зображення в саму кнопку Telegram не дозволяє."""
    rows = []
    for m in masters():
        if slots.hidden(CFG, m):
            continue
        label = slots.title(CFG, m)
        if m.get("role"):
            label += " · " + m["role"]
        rows.append([btn(label, "mcard:" + m["id"])])
    rows.append([btn("← Назад", "act:menu")])
    show(chat_id, message_id,
         "<b>Наші майстри</b>\nОберіть, щоб подивитись фото, графік і послуги.",
         inline(rows))


def screen_master_card(chat_id, message_id, mid):
    m = master_by_id(mid)
    if not m:
        screen_masters_list(chat_id, message_id)
        return
    lines = ["<b>%s</b>" % esc_html(slots.title(CFG, m))]
    if m.get("role"):
        lines.append(m["role"])
    if m.get("about"):
        lines += ["", m["about"]]
    lines += ["", "<b>Графік</b>", schedule_text(m), "", "<b>Послуги</b>"]
    ms = master_services(m)
    sids = list(ms.keys()) if ms or m.get("_own") else [s["id"] for s in CFG.get("services", [])]
    for sid in sids:
        s = service_by_id(sid)
        if s:
            dur = human_duration(duration_of(sid, m))
            lines.append("%s%s — %s" % (s["name"], " · ~" + dur if dur else "",
                                        price_of(sid, m)))
    text = "\n".join(lines)
    kb = inline([[btn("Записатися до майстра", "mbook:" + mid)],
                 [btn("← Усі майстри", "act:masters")]])

    refs = photo_list(m)
    if not refs:
        show(chat_id, message_id, text, kb)
        return

    if len(refs) == 1:
        if len(text) <= 1000:
            send_image(chat_id, m["id"], refs[0], text, kb)
        else:
            send_image(chat_id, m["id"], refs[0], "<b>%s</b>" % m["name"])
            send(chat_id, text, kb)
        return

    # Два й більше фото — альбомом, одним повідомленням. Кнопки окремо:
    # до альбому Telegram інлайн-клавіатуру не чіпляє.
    if send_album(chat_id, m["id"], refs[:10],
                  text if len(text) <= 1000 else None) is None:
        send_image(chat_id, m["id"], refs[0], text, kb)
        return
    if len(text) > 1000:
        send(chat_id, text)
    send(chat_id, "Записатися до майстра?", kb)


def screen_master_services(chat_id, message_id, mid):
    m = master_by_id(mid)
    if not m:
        screen_masters_list(chat_id, message_id)
        return
    ms = master_services(m)
    sids = list(ms.keys()) if ms or m.get("_own") else [s["id"] for s in CFG.get("services", [])]
    rows = []
    for sid in sids:
        s = service_by_id(sid)
        if s:
            rows.append([btn("%s — %s" % (s["name"], price_of(sid, m)),
                             "msvc:%s:%s" % (mid, sid))])
    rows.append([btn("← Назад", "mcard:" + mid)])
    show(chat_id, message_id, "<b>%s</b>\nОберіть послугу:" % m["name"],
         inline(rows))


def screen_my_booking(chat_id, message_id):
    row = active_booking(chat_id)
    if not row:
        show(chat_id, message_id, "Активних записів нема.",
             inline([[btn("Записатися", "act:book")], [btn("← Меню", "act:menu")]]))
        return

    lines = ["<b>Ваш запис #%d</b>" % row["id"], "",
             "Послуга: %s" % row["service"]]
    if row["master_name"]:
        lines.append("Майстер: %s" % row["master_name"])
    lines += ["Коли: %s" % pretty_slot(row["slot"]),
              "Імʼя: %s" % row["name"],
              "Телефон: %s" % row["phone"]]
    if row["price"]:
        lines.append("Ціна: <s>%s</s> %s  <b>−%d%%</b>" % (row["price_full"], row["price"], row["discount"])
                     if row["discount"] and row["price_full"] else "Ціна: %s" % row["price"])

    rows = []
    dep = row["deposit"] or 0
    if dep and row["paid"]:
        lines += ["", "<b>Передоплата %s — оплачено.</b>" % money(dep),
                  "Чекаємо вас у призначений час."]
    elif dep and row["pay_said"]:
        lines += ["", "<b>Передоплата %s — перевіряємо.</b>" % money(dep),
                  "Щойно побачимо надходження, підтвердимо."]
    elif dep:
        lines += ["", "<b>Передоплата %s — ще не оплачена.</b>" % money(dep)]
        if row["pay_till"]:
            lines.append("Тримаємо час до %s." % pretty_slot(row["pay_till"]))
        url = (pay_cfg().get("link") or "").strip()
        if url:
            param = (pay_cfg().get("link_amount_param") or "").strip()
            if param:
                url += ("&" if "?" in url else "?") + "%s=%d" % (param, dep)
            rows.append([{"text": "Оплатити %s" % money(dep), "url": url}])
        else:
            card = (pay_cfg().get("card") or "").strip()
            if card:
                lines += ["", "Переказ на картку — натисніть на номер, "
                              "щоб скопіювати:", "<code>%s</code>" % card]
                if pay_cfg().get("card_holder"):
                    lines.append("Отримувач: %s" % pay_cfg()["card_holder"])
            elif pay_cfg().get("requisites"):
                lines += ["", pay_cfg()["requisites"]]
        lines += ["", PROOF_NOTE]
        rows.append([btn("Я оплатив", "paid:%d" % row["id"])])

    rows.append([btn("Скасувати запис", "unbook:%d" % row["id"])])
    rows.append([btn("← Меню", "act:menu")])
    show(chat_id, message_id, "\n".join(lines), inline(rows))


def ask_name(chat_id):
    send(chat_id, "Як вас записати? Напишіть ім'я.",
         inline([[btn("← Скасувати запис", "act:menu")]]))


def screen_whofor(chat_id, message_id, d, row):
    """Повторний клієнт: себе чи когось іншого він записує."""
    head = "<b>%s</b>" % d.get("service_name", "")
    if d.get("master_name"):
        head += " · " + d["master_name"]
    head += "\n" + pretty_slot(d.get("slot", ""))
    text = head + "\n\nКого записуємо?"
    rows = [[btn("Себе", "who:self")],
            [btn("Іншу людину", "who:other")],
            [btn("← Скасувати запис", "act:menu")]]
    set_state(chat_id, "whofor", d)
    if message_id:
        show(chat_id, message_id, text, inline(rows))
    else:
        send(chat_id, text, inline(rows))


def screen_mydata(chat_id, message_id, d):
    """Звірка даних: щоб не питати ім'я й телефон удруге."""
    text = ("<b>Ваші дані</b>\n\n%s\n%s\n\nВсе вірно?"
            % (d.get("name", ""), d.get("phone", "")))
    rows = [[btn("Так, записати", "data:ok")],
            [btn("Змінити дані", "data:edit")],
            [btn("← Скасувати запис", "act:menu")]]
    set_state(chat_id, "mydata", d)
    if message_id:
        show(chat_id, message_id, text, inline(rows))
    else:
        send(chat_id, text, inline(rows))


def after_slot(chat_id, message_id, d):
    """Час обрано. Далі або звичайне питання імені, або гілка для своїх."""
    row = last_visit(chat_id=chat_id)
    if row and row["name"] and row["phone"]:
        kab = kab_mod()
        with db() as conn:
            d["last_name"] = (kab.client_name(conn, row["phone"]) if kab else "") or row["name"]
        d["last_phone"] = row["phone"]
        screen_whofor(chat_id, message_id, d, row)
        return
    set_state(chat_id, "name", d)
    ask_name(chat_id)


def ask_phone(chat_id):
    kb = {"keyboard": [[{"text": "Надіслати мій номер", "request_contact": True}]],
          "resize_keyboard": True, "one_time_keyboard": True}
    send(chat_id, "Залиште номер телефону — майстер передзвонить, "
                  "якщо щось зміниться.", kb)


ASK_HINT = "<i>Відповідайте на це повідомлення — відповідь піде клієнту.</i>"

PROOF_NOTE = ("Після переказу натисніть <b>«Я оплатив»</b> або надішліть сюди квитанцію — "
              "адміністратор перевірить і підтвердить оплату.")


def ask_payment(chat_id, bid, d, amount=None, forced=False):
    """Після запису просимо передоплату. Повертає True, якщо крок показано.

    forced — передоплату призначив працівник вручну зі сторінки розкладу.
    Тоді питаємо її навіть якщо автоматична передоплата вимкнена, але тільки
    коли в налаштуваннях є реквізити: інакше клієнту нема куди платити.
    """
    mode = pay_mode()
    if amount is None:
        amount = deposit_for(d)
    if (forced or d.get("missed")) and mode == "off" and has_requisites():
        mode = "link"
    if mode == "off" or amount <= 0:
        return False

    with db() as conn:
        conn.execute("UPDATE bookings SET deposit=?, pay_mode=? WHERE id=?",
                     (amount, mode, bid))
        if not forced:                       # клієнт записався сам: без оплати тримаємо 2 години
            conn.execute("UPDATE bookings SET pay_till=? WHERE id=?",
                         (slots.pay_deadline(now(), d.get("slot")), bid))
        till = conn.execute("SELECT pay_till FROM bookings WHERE id=?", (bid,)).fetchone()[0]

    note = ("" if till else pay_cfg().get("note")) or "Решту платите на місці."
    if till:
        note = "Тримаємо час за вами до <b>%s</b>. Без оплати запис зніметься сам. " % pretty_slot(till) + note

    if d.get("missed") and not forced:
        note = "Просимо передоплату, бо попередні візити не відбулися. " + note

    if mode == "invoice":
        ok = call("sendInvoice", chat_id=chat_id,
                  title="Передоплата · %s" % d.get("service_name", "запис"),
                  description="%s, %s. %s" % (
                      d.get("master_name") or CFG.get("business", ""),
                      pretty_slot(d.get("slot", "")), note),
                  payload="booking:%d" % bid,
                  provider_token=pay_cfg()["provider_token"],
                  currency=pay_cfg().get("currency", "UAH"),
                  prices=[{"label": "Передоплата", "amount": amount * 100}])
        if ok:
            return True
        print("Рахунок не надіслався, показуємо реквізити", file=sys.stderr)

    # Кнопка прямого переходу: одне натискання — і клієнт уже на оплаті.
    # Працює тільки з посиланням платіжного сервісу: з самого номера картки
    # такої сторінки не існує, тому для картки показуємо номер, який
    # копіюється дотиком.
    url = (pay_cfg().get("link") or "").strip()
    if url:
        param = (pay_cfg().get("link_amount_param") or "").strip()
        if param:
            url += ("&" if "?" in url else "?") + "%s=%d" % (param, amount)

    lines = ["<b>Передоплата %s</b>" % money(amount), "", note]
    rows = []
    if url:
        rows.append([{"text": "Оплатити %s" % money(amount), "url": url}])
    else:
        card = (pay_cfg().get("card") or "").strip()
        if card:
            lines += ["", "Переказ на картку — натисніть на номер, "
                          "щоб скопіювати:", "<code>%s</code>" % card]
            if pay_cfg().get("card_holder"):
                lines.append("Отримувач: %s" % pay_cfg()["card_holder"])
            lines.append("Сума: <b>%s</b>" % money(amount))
        elif pay_cfg().get("requisites"):
            lines += ["", pay_cfg()["requisites"]]
    lines += ["", PROOF_NOTE]
    rows.append([btn("Я оплатив", "paid:%d" % bid)])
    rows.append([btn("Скасувати запис", "unbook:%d" % bid)])

    send(chat_id, "\n".join(lines), inline(rows))
    return True


def said(bid):
    """Клієнт каже, що оплатив: далі запис чекає на рішення закладу й сам не зникає."""
    with db() as conn:
        conn.execute("UPDATE bookings SET pay_said=? WHERE id=? AND pay_said IS NULL",
                     (now().isoformat(timespec="seconds"), bid))


def ask_team_paid(row, client_chat=None):
    bid = row["id"]
    for tgt, mid in notify("<b>Клієнт каже, що оплатив</b>\nЗапис #%d · %s\n%s · %s\nПередоплата: %s"
                           % (bid, row["service"], row["name"], row["phone"], money(row["deposit"] or 0)),
                           inline([[btn("Підтвердити оплату", "payok:%d" % bid)], [btn("Попросити квитанцію", "payno:%d" % bid)]]),
                           client_chat=client_chat, booking_id=bid, kind="pay", row=row):
        remember_pay_msg(bid, tgt, mid)


def pay_reject(row):
    """Просимо в клієнта квитанцію і знову чекаємо 2 години."""
    till = slots.pay_deadline(now(), row["slot"])
    with db() as conn:
        n = conn.execute("UPDATE bookings SET pay_said=NULL, pay_till=?, rec_ask=? WHERE id=? AND status='new'"
                         " AND IFNULL(paid,0)=0", (till, now().isoformat(timespec="seconds"), row["id"])).rowcount
    if n:
        tell_reject(row, till)
    return n > 0


def tell_reject(row, till):
    if (row["chat_id"] or 0) > 0:
        send(row["chat_id"], "<b>Надішліть, будь ласка, квитанцію про оплату %s.</b>\n"
                             "Просто прикріпіть її сюди: файл із банку або скрін екрана.\n\nТримаємо час за вами до %s."
             % (money(row["deposit"] or 0), pretty_slot(till)), inline([[btn("Мій запис", "act:mybooking")]]))


_last_pay_tick = 0.0


def unpaid_tick(force=False):
    """Раз на хвилину знімаємо записи, які клієнти не оплатили вчасно."""
    global _last_pay_tick
    if not force and time.time() - _last_pay_tick < 60:
        return 0
    _last_pay_tick = time.time()
    n, gone = now().isoformat(timespec="minutes"), 0
    with db() as conn:
        rows = conn.execute("SELECT * FROM bookings WHERE pay_till < ? AND status='new' AND deposit > 0"
                            " AND IFNULL(paid,0)=0 AND pay_said IS NULL", (n,)).fetchall()
    for r in rows:
        with db() as conn:                   # клієнт міг натиснути «Я оплатив» щойно
            ok = conn.execute("UPDATE bookings SET status='cancelled' WHERE id=? AND status='new'"
                              " AND IFNULL(paid,0)=0 AND pay_said IS NULL", (r["id"],)).rowcount
        if not ok:
            continue
        gone += 1
        if (r["chat_id"] or 0) > 0:
            send(r["chat_id"], "Запис #%d на %s знято: передоплата не надійшла вчасно.\n"
                               "Записатися ще раз можна будь-коли." % (r["id"], pretty_slot(r["slot"])),
                 inline([[btn("Записатися", "act:book")]]))
        notify("<b>Запис #%d знято — немає передоплати</b>\n%s\n%s\n%s · %s"
               % (r["id"], r["service"] or "", pretty_slot(r["slot"]), r["name"], r["phone"]), booking_id=r["id"],
               kind="cancel", row=r)
        sheet_send(r["id"], "Скасування")
    return gone


def cancel_own(row):
    """Клієнт скасував сам і вчасно. Якщо платив наперед — ставимо позначку «повернути». → текст про гроші."""
    back = (row["deposit"] or 0) > 0 and (row["paid"] or row["pay_said"])
    with db() as conn:
        conn.execute("UPDATE bookings SET status='cancelled', refund=? WHERE id=?", (1 if back else 0, row["id"]))
    return "\nПередоплату %s заклад вам поверне." % money(row["deposit"]) if back and row["paid"] else \
           "\nПередоплату %s заклад поверне, щойно перевірить надходження." % money(row["deposit"]) if back else ""


def refund_note(row):
    if (row["deposit"] or 0) > 0 and (row["paid"] or row["pay_said"]):
        return "\n<b>Поверніть передоплату %s</b>%s" % (
            money(row["deposit"]), "" if row["paid"] else " — клієнт казав, що оплатив, перевірте надходження")
    return ""


def take_paid(bid):
    """Позначити оплаченим. False — уже підтвердили (у кабінеті чи інший працівник) або запис знято."""
    with db() as conn:
        return conn.execute("UPDATE bookings SET paid=1, paid_at=? WHERE id=? AND status='new' AND IFNULL(paid,0)=0",
                            (now().isoformat(timespec="seconds"), bid)).rowcount > 0


def mark_paid(bid, by_admin=False):
    with db() as conn:
        conn.execute("UPDATE bookings SET paid=1, paid_at=? WHERE id=?",
                     (now().isoformat(timespec="seconds"), bid))
        row = conn.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
    if not row:
        return None
    sheet_send(bid, "Оплата")
    lines = ["<b>Оплату прийнято, запис підтверджено.</b>", "",
             row["service"]]
    if row["master_name"]:
        lines.append("Майстер: %s" % row["master_name"])
    lines += [pretty_slot(row["slot"]), "", "Чекаємо вас."]
    if (row["chat_id"] or 0) > 0:
        send(row["chat_id"], "\n".join(lines))
    for target in team_for("pay", row):
        if by_admin and target == row["chat_id"]:
            continue
        send(target, "Запис #%d оплачено (%s)." % (bid, money(row["deposit"] or 0)))
    return row


def reminder_sent(bid, minutes):
    with db() as conn:
        return conn.execute(
            "SELECT 1 FROM reminders WHERE booking_id=? AND minutes=?",
            (bid, minutes)).fetchone() is not None


def mark_reminder(bid, minutes):
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO reminders(booking_id, minutes, sent_at)"
                     " VALUES(?,?,?)",
                     (bid, minutes, now().isoformat(timespec="seconds")))


def when_phrase(slot):
    n = (slot.date() - now().date()).days
    return "%s о %s чекаємо вас" % ("Сьогодні" if n <= 0 else "Завтра" if n == 1
                                    else "%d %s" % (slot.day, MONTHS[slot.month - 1]), slot.strftime("%H:%M"))


def send_reminder(row):
    at = parse_dt(row["slot"])
    lines = ["<b>%s</b>" % when_phrase(at), "", row["service"] or ""]
    if row["master_name"]:
        lines.append("Майстер: %s" % row["master_name"])
    rows, dep = [], row["deposit"] or 0
    if dep and not row["paid"] and not row["pay_said"]:
        lines += ["", "Передоплата %s ще не надійшла." % money(dep)]
        url = (pay_cfg().get("link") or "").strip()
        if url:
            param = (pay_cfg().get("link_amount_param") or "").strip()
            if param:
                url += ("&" if "?" in url else "?") + "%s=%d" % (param, dep)
            rows.append([{"text": "Оплатити %s" % money(dep), "url": url}])
        elif pay_cfg().get("card"):
            lines += ["Картка: <code>%s</code>" % pay_cfg()["card"].strip()]
        elif pay_cfg().get("requisites"):
            lines += ["", pay_cfg()["requisites"]]
        rows.append([btn("Я оплатив", "paid:%d" % row["id"])])

    last = [] if row["sure"] else [btn("Буду", "willcome:%d" % row["id"])]
    if at - now() >= timedelta(hours=slots.cancel_hours(CFG)):
        last.append(btn("Скасувати", "unbook:%d" % row["id"]))
    else:
        lines += ["", "Якщо є потреба скасувати запис, зателефонуйте нам%s." % tel_tail()]
    if last:
        rows.append(last)
    send(row["chat_id"], "\n".join(lines), inline(rows) if rows else None)


_last_tick = 0.0


def miniapp_url():
    """Адреса сторінки розкладу. Telegram відкриває лише https."""
    u = (CFG.get("miniapp_url") or "").strip()
    return u if u.startswith("https://") else ""


def staff_ids():
    """Кому показувати розклад в особистому чаті.

    Лише власник. Майстри дивляться його в робочій групі — там доступ
    дає саме членство в групі, і не треба збирати їхні id руками.
    """
    return set(CFG.get("admin_ids") or [])


def freeapp_url():
    """Та сама сторінка, але в режимі «вільні години».

    Клієнту нема чого бачити чужі імена й телефони, тому режим вирішує
    не сторінка, а кнопка: сервер віддає клієнту лише порожні місця.
    """
    u = miniapp_url()
    if not u:
        return ""
    return u + ("&" if "?" in u else "?") + "v=free"


def free_button(label="Вільні години"):
    u = freeapp_url()
    return wapp(label, u) if u else None


def miniapp_link():
    """Пряме посилання t.me на застосунок розкладу.

    У групах Telegram не дозволяє кнопки типу web_app — тільки приватні
    чати. Зате звичайне посилання t.me відкриває той самий застосунок
    усередині Telegram, і в групі воно працює.
    """
    u = (CFG.get("miniapp_link") or "").strip()
    return u if u.startswith("https://t.me/") else ""


def schedule_button(label="Розклад", group=False):
    """У приватному чаті — кнопка-застосунок, у групі — посилання."""
    if group:
        link = miniapp_link()
        return inline([[lnk(label, link)]]) if link else None
    u = miniapp_url()
    return inline([[wapp(label, u)]]) if u else None


def reset_menu_button(chat_id):
    """Кнопка біля поля вводу — список команд.

    Telegram дає там одне місце: або команди, або застосунок. Тримаємо
    команди, бо вони показують усе, що бот уміє; розклад і вільні
    години відкриваються кнопками з головного меню.
    """
    return call("setChatMenuButton", chat_id=chat_id,
                menu_button={"type": "commands"}) is not None


def pin_schedule(chat_id, title=None):
    """Надіслати кнопку розкладу в групу і закріпити її вгорі чату."""
    kb = schedule_button(group=True)
    if not kb:
        return False
    res = send(chat_id, title or "<b>Розклад закладу</b>", kb)
    if isinstance(res, dict) and res.get("message_id"):
        call("pinChatMessage", chat_id=chat_id,
             message_id=res["message_id"], disable_notification=True)
    return True


def send_schedule(chat_id, title=None):
    """Надіслати кнопку, яка відкриває календар."""
    kb = schedule_button()
    if not kb:
        send(chat_id, "Розклад не підключено: у config.json порожній "
                      "<code>miniapp_url</code>.")
        return False
    send(chat_id, title or
         "<b>Розклад закладу</b>\n\nУсі записи в одному місці: місяць, "
         "окремий день і кожен майстер своєю колонкою. Дотик по запису — "
         "клієнт, телефон, послуга та стан оплати.", kb)
    return True


def fb_cfg():
    c = CFG.get("feedback") or {}
    return c if c.get("enabled") else {}


def wb_cfg():
    c = CFG.get("winback") or {}
    return c if c.get("enabled") else {}


def opted_out(chat_id):
    with db() as conn:
        return conn.execute("SELECT 1 FROM optout WHERE chat_id=?",
                            (chat_id,)).fetchone() is not None


def booking_end(row):
    """Коли візит закінчився. Тривалість беремо з послуги, інакше година."""
    start = parse_dt(row["slot"])
    if start is None:
        return None
    return start + timedelta(minutes=int(row["minutes"] or 60))


def announce_tick():
    """Записи, додані працівником зі сторінки розкладу.

    Сторінка пише в базу напряму, бо вона окремий процес і не має
    доступу до Telegram. Повідомити команду й дописати рядок у таблицю
    може тільки бот, тож він забирає такі записи тут.
    """
    try:
        with db() as conn:
            rows = conn.execute(
                "SELECT * FROM bookings WHERE announced=0 ORDER BY id"
            ).fetchall()
    except sqlite3.OperationalError:
        return                    # стара база ще без колонки
    for r in rows:
        who = r["source"] or "працівник"
        note = ["<b>Новий запис #%d</b>" % r["id"], r["service"] or ""]
        if r["master_name"]:
            note.append("Майстер: %s" % r["master_name"])
        if r["price"]:
            note.append("Ціна: %s" % r["price"] + (" замість %s (знижка %d%%)" % (r["price_full"], r["discount"])
                                                   if r["discount"] and r["price_full"] else ""))
        note += [pretty_slot(r["slot"] or ""),
                 "%s · %s" % (esc_html(r["name"] or ""), esc_html(r["phone"] or ""))]
        if r["username"]:
            note.append("@%s" % r["username"])
        if r["comment"]:
            note.append(esc_html(r["comment"]))
        if (r["deposit"] or 0) > 0 and not r["paid"] and r["pay_till"]:
            note.append("Передоплата %s — чекаємо до %s" % (money(r["deposit"]), pretty_slot(r["pay_till"])))
        if who == "сайт":
            note.append("<i>Клієнт записався сам на сайті закладу</i>")
        else:
            note.append("<i>Додав %s через розклад</i>" % plain_name(who))
        link = claim_link(r["claim"])
        if link:
            note += ["", "Надішліть клієнту це посилання — там його запис"
                         + (" і реквізити для передоплати:"
                            if (r["deposit"] or 0) > 0 else ":"),
                     link]
        notify("\n".join(note), booking_id=r["id"], kind="new", row=r, by="" if who == "сайт" else who)
        sheet_send(r["id"], "Новий запис")
        with db() as conn:
            conn.execute("UPDATE bookings SET announced=1 WHERE id=?", (r["id"],))


def kabinet_host():
    """Адреса сервера, де живе сторінка розкладу (і кабінет)."""
    u = (CFG.get("miniapp_url") or "").strip()
    p = urllib.parse.urlsplit(u)
    return "%s://%s" % (p.scheme, p.netloc) if p.scheme == "https" and p.netloc else ""


def may_open_kabinet(user_id):
    if user_id in (CFG.get("admin_ids") or []):
        return True
    g = group_id()
    if not g:
        return False
    m = call("getChatMember", chat_id=g, user_id=user_id)
    return isinstance(m, dict) and m.get("status") == "creator"


def send_kabinet(chat_id):
    """/kabinet — запасний вхід власника. Решта входить за поштою."""
    if chat_id <= 0:
        return
    if not may_open_kabinet(chat_id):
        h = kabinet_host()
        send(chat_id, "Працівники входять у кабінет за поштою%s. Посилання для першого входу надсилає власник закладу."
             % ((": " + h + "/" + os.path.basename(HERE) + "/vkhid") if h else ""))
        return
    host = kabinet_host()
    if not host:
        send(chat_id, "Кабінет ще не налаштований: немає адреси сервера.")
        return
    kab = kab_mod()
    if not kab:
        send(chat_id, "Кабінет ще не встановлений на сервері.")
        return
    tok = kab.new_login(os.path.dirname(HERE), os.path.basename(HERE), chat_id)
    url = "%s/%s/kabinet/?t=%s" % (host, os.path.basename(HERE), tok)
    send(chat_id, "Кабінет закладу. Посилання одноразове і діє 10 хвилин, "
                  "на цьому пристрої вхід триматиметься 30 днів.",
         keyboard={"inline_keyboard": [[{"text": "Відкрити кабінет", "url": url}]]})


def web_events_tick():
    """Скасування й перенесення, зроблені в кабінеті на сайті.

    Сайт пише в базу, а сповістити групу й клієнта може лише бот.
    """
    try:
        with db() as conn:
            evs = conn.execute("SELECT * FROM web_events WHERE done=0 ORDER BY id").fetchall()
    except sqlite3.OperationalError:
        return                    # кабінетом ще не користувались
    for e in evs:
        r = booking_of(e["booking_id"])
        if r:
            by = plain_name(e["by"] or "працівник")
            if e["kind"] == "cancel":
                notify("<b>Скасування #%d</b>\n%s\n%s\n%s · %s\n<i>Скасував %s у кабінеті</i>"
                       % (r["id"], r["service"] or "", pretty_slot(e["old_slot"] or r["slot"]),
                          r["name"], r["phone"], by), booking_id=r["id"], kind="cancel", row=r, by=e["by"] or "")
                if (r["chat_id"] or 0) > 0:
                    send(r["chat_id"], "Ваш запис на %s (%s) скасовано закладом.%s\n"
                         "Записатися на інший час: /start"
                         % (pretty_slot(e["old_slot"] or r["slot"]), r["service"] or "",
                            "\nПередоплату %s заклад вам поверне." % money(r["deposit"]) if r["refund"] == 1 and r["paid"] else ""))
                sheet_send(r["id"], "Скасування")
            elif e["kind"] == "move":
                mst = (" · %s" % r["master_name"]) if r["master_name"] else ""
                notify("<b>Перенесення #%d</b>\n%s%s\nБуло: %s\nСтало: %s\n%s · %s\n"
                       "<i>Переніс %s у кабінеті</i>"
                       % (r["id"], r["service"] or "", mst, pretty_slot(e["old_slot"]),
                          pretty_slot(r["slot"]), r["name"], r["phone"], by),
                       booking_id=r["id"], kind="move", row=r, by=e["by"] or "")
                if (r["chat_id"] or 0) > 0:
                    send(r["chat_id"], "Ваш запис перенесено.\nБуло: %s\nСтало: %s%s\n"
                         "Якщо час не підходить — напишіть нам."
                         % (pretty_slot(e["old_slot"]), pretty_slot(r["slot"]), mst))
                sheet_send(r["id"], "Перенесення")
            elif e["kind"] == "miss":
                miss_refresh(r["slot"][:10])
            elif e["kind"] == "said":        # «Я оплатив» на сторінці закладу
                if not r["paid"] and r["status"] == "new":
                    ask_team_paid(r, r["chat_id"] if (r["chat_id"] or 0) > 0 else None)
            elif e["kind"] == "rec":         # квитанція зі сторінки закладу
                if not r["paid"] and r["status"] == "new":
                    team_receipt(r)
            elif e["kind"] == "payok":
                mark_paid(r["id"])
                close_pay_buttons(r["id"], "Оплату запису #%d підтверджено у кабінеті (%s)." % (r["id"], by))
            elif e["kind"] == "payno":
                if r["status"] == "new" and not r["paid"]:
                    tell_reject(r, r["pay_till"])
                close_pay_buttons(r["id"], "Запис #%d: клієнта попросили надіслати квитанцію (%s у кабінеті)." % (r["id"], by))
            elif e["kind"] == "refund" and (r["chat_id"] or 0) > 0:
                send(r["chat_id"], "Заклад повернув вам передоплату %s за скасований запис." % money(r["deposit"] or 0))
        with db() as conn:
            conn.execute("UPDATE web_events SET done=1 WHERE id=?", (e["id"],))


def reminders_tick(force=False):
    """Викликається з головного циклу. Шле нагадування, яких ще не було."""
    global _last_tick
    if not force and time.time() - _last_tick < 60:
        return 0
    _last_tick = time.time()
    rem = slots.rem_rules(CFG)
    if not rem["on"]:
        return 0
    n, sent = now(), 0
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM bookings WHERE status='new' AND chat_id > 0 AND slot > ? AND slot < ?",
            (n.isoformat(timespec="minutes"), (n + timedelta(days=5)).isoformat(timespec="minutes"))).fetchall()
    for r in rows:
        slot, made, due = parse_dt(r["slot"]), parse_dt(r["created"]), False
        if slot is None:
            continue
        for i, (on, h) in enumerate(rem["h"]):
            key = -1 - i                     # перше й друге; 1440 — так позначала попередня версія
            if not on or reminder_sent(r["id"], key) or (i == 0 and reminder_sent(r["id"], 1440)):
                continue
            at = slots.remind_at(slot, h)
            if n < at:
                continue
            mark_reminder(r["id"], key)
            # запізніле (бот був вимкнений) або запис зробили вже після цього часу — не надсилаємо
            if n <= at + timedelta(hours=2) and (made is None or made < at):
                due = True
        if due:                              # два разом не шлемо
            send_reminder(r)
            sent += 1
    return sent


_last_fb_tick = 0


def feedback_tick(force=False):
    """Невдовзі після візиту просимо оцінити майстра: п'ять кнопок, один дотик. Час — у «Налаштуваннях»."""
    global _last_fb_tick
    fb = slots.fb_rules(CFG)
    if not fb["on"]:
        return 0
    if not force and time.time() - _last_fb_tick < 60:
        return 0
    _last_fb_tick = time.time()

    after, n, asked = timedelta(minutes=fb["min"]), now(), 0
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM bookings WHERE status='new' AND asked_at IS NULL AND rating IS NULL AND chat_id > 0"
            " AND IFNULL(miss,0)=0 AND slot < ? AND slot > ?",
            (n.isoformat(timespec="minutes"), (n - timedelta(days=4)).isoformat(timespec="minutes"))).fetchall()
    for r in rows:
        end = booking_end(r)
        if end is None or n < end + after:
            continue
        with db() as conn:
            conn.execute("UPDATE bookings SET asked_at=? WHERE id=?", (n.isoformat(timespec="seconds"), r["id"]))
        # Якщо візит був давно, питати вже пізно — просто закриваємо.
        if n <= end + after + timedelta(hours=48) and not opted_out(r["chat_id"]):
            send(r["chat_id"], "<b>Як вам візит?</b>\n%s%s\n\nОцініть від 1 до 5 — один дотик."
                 % (r["service"] or "", " · " + r["master_name"] if r["master_name"] else ""),
                 inline([[btn("%d ★" % i, "fb:%d:%d" % (r["id"], i)) for i in range(1, 6)]]))
            asked += 1
    return asked


# ─── «Не прийшов»: увечері одне повідомлення команді, імена — кнопки ───
_last_miss_tick = 0.0


def day_visits(day):
    with db() as conn:
        return conn.execute("SELECT * FROM bookings WHERE status='new' AND slot >= ? AND slot < ? ORDER BY slot",
                            (day, day + "T99")).fetchall()


def miss_card(rows):
    n = len(rows)
    word = "візит" if n % 10 == 1 and n != 11 else "візити" if n % 10 in (2, 3, 4) and n not in (12, 13, 14) else "візитів"
    text = ("<b>Сьогодні: %d %s</b>\nХтось не прийшов? Натисніть на імʼя.\n"
            "Якщо прийшли всі, нічого робити не треба." % (n, word))
    return text, inline([[btn(("✗ %s %s — не було" if r["miss"] else "%s %s")
                              % (r["slot"][11:16], (r["name"] or "Клієнт")
                                 + ("" if r["miss"] or not r["master_name"] else " · " + r["master_name"].split(" ")[0])),
                              "miss:%d" % r["id"])] for r in rows[:80]])


def miss_tick(force=False):
    """Коли заклад зачинився і всі візити закінчились — раз на день."""
    global _last_miss_tick
    if not force and time.time() - _last_miss_tick < 60:
        return 0
    _last_miss_tick = time.time()
    n = now()
    day = n.date().isoformat()
    if setting("miss_day") == day:
        return 0
    rows = day_visits(day)
    if not rows:
        return 0
    span, at = slots.biz_week(CFG)[n.weekday()], n.hour * 60 + n.minute
    ends = [slots._min(r["slot"][11:16]) + int(r["minutes"] or 60) for r in rows]
    if at < min(max(ends + ([slots._min(span[1])] if span else [])) + 5, 23 * 60 + 45):
        return 0
    set_setting("miss_day", day)
    text, kb = miss_card(rows)
    set_setting("miss_msgs", json.dumps({"day": day, "msgs": notify(text, kb)}))
    return 1


def miss_refresh(day):
    """Позначку поставили в кабінеті чи в іншому чаті — оновлюємо всі копії повідомлення."""
    try:
        st = json.loads(setting("miss_msgs") or "{}")
    except ValueError:
        return
    if st.get("day") != day:
        return
    text, kb = miss_card(day_visits(day))
    for c, m in st["msgs"]:
        edit(c, m, text, kb)


def save_rating(bid, stars):
    with db() as conn:
        conn.execute("UPDATE bookings SET rating=?, rated_at=? WHERE id=?",
                     (stars, now().isoformat(timespec="seconds"), bid))
    return booking_of(bid)


def thanks_for_rating(chat_id, message_id, row, stars):
    link = ((CFG.get("feedback") or {}).get("link") or "").strip()
    rows = []
    if stars >= 4 and link.startswith("http"):
        rows.append([lnk("Залишити відгук · %s" % ((CFG.get("feedback") or {}).get("link_label") or "онлайн"), link)])
    rows.append([btn("Готово", "act:menu")])
    ask = get_state(chat_id)[0] in ("menu", "fb_text")          # посеред запису слова клієнта не перехоплюємо
    if ask:
        set_state(chat_id, "fb_text", {"bid": row["id"], "at": time.time()})
    show(chat_id, message_id,
         "%s\n%s%s" % ("★" * stars + "☆" * (5 - stars),
                       "Дякуємо! Дуже приємно." if stars >= 4 else "Дякуємо за чесність. Шкода, що так вийшло.",
                       "\n\nХочете додати кілька слів? Напишіть їх сюди. Оцінку й коментар буде видно на сторінці "
                       "майстра, з вашого імені — лише імʼя." if ask else ""), inline(rows))
    if stars <= 3:
        notify("<b>Низька оцінка: %d з 5</b>\n%s" % (stars, visit_line(row)), client_chat=chat_id, booking_id=row["id"], kind="low", row=row)


def visit_line(row):
    return "Запис #%d · %s%s\n%s · %s" % (row["id"], row["service"], (" · " + row["master_name"]) if row["master_name"] else "",
                                         row["name"], row["phone"])


def save_comment(chat_id, bid, text):
    with db() as conn:
        conn.execute("UPDATE bookings SET rating_text=?, text_hide=0 WHERE id=?", (text[:500], bid))
    row = booking_of(bid)
    clear_state(chat_id)
    send(chat_id, "Дякуємо за відгук!", inline([[btn("← Меню", "act:menu")]]))
    if row:
        notify("<b>Відгук: %s з 5</b>\n%s\n\n%s" % (row["rating"], visit_line(row), esc_html(text[:500])),
               inline([[btn("Сховати текст на сайті", "revhide:%d" % bid)]]), client_chat=chat_id, booking_id=bid)


# --------------------------------------------------------------------------
# Повернення сплячих клієнтів
# --------------------------------------------------------------------------

def sleeping_clients():
    """Хто давно не був і не має запису попереду."""
    cfg = wb_cfg()
    if not cfg:
        return []
    days = int(cfg.get("after_days", 90))
    cool = int(cfg.get("cooldown_days", 90))
    n = now()
    edge = (n - timedelta(days=days)).isoformat(timespec="seconds")
    cool_edge = (n - timedelta(days=cool)).isoformat(timespec="seconds")
    future = n.isoformat(timespec="minutes")
    with db() as conn:
        rows = conn.execute("""
            SELECT b.chat_id, MAX(b.slot) AS last_slot, MAX(b.name) AS name
            FROM bookings b
            WHERE b.status='new' AND b.chat_id > 0
            GROUP BY b.chat_id
            HAVING MAX(b.slot) < ?
               AND (SELECT COUNT(*) FROM bookings f
                    WHERE f.chat_id = b.chat_id AND f.status='new'
                      AND f.slot > ?) = 0
               AND (SELECT COUNT(*) FROM optout o
                    WHERE o.chat_id = b.chat_id) = 0
               AND (SELECT COUNT(*) FROM winback w
                    WHERE w.chat_id = b.chat_id AND w.sent_at > ?) = 0
            """, (edge, future, cool_edge)).fetchall()
    return rows


def winback_send(limit=50):
    """Надіслати сплячим запрошення повернутись. Повертає, скільком пішло."""
    cfg = wb_cfg()
    if not cfg:
        return 0
    text = (cfg.get("text") or "").strip() or (
        "Давно вас не бачили. Якщо захочете — запис відкритий, "
        "обрати час можна просто тут.")
    sent = 0
    for r in sleeping_clients()[:limit]:
        greet = ("%s, " % r["name"]) if r["name"] else ""
        ok = send(r["chat_id"], greet + text,
                  inline([[btn("Записатися", "act:book")],
                          [btn("Більше не писати", "nomail")]]))
        with db() as conn:
            conn.execute("INSERT OR REPLACE INTO winback(chat_id, sent_at)"
                         " VALUES(?,?)",
                         (r["chat_id"], now().isoformat(timespec="seconds")))
        if ok:
            sent += 1
        time.sleep(0.2)   # Telegram не любить залпів
    return sent


def active_booking(chat_id):
    """Найближчий незавершений запис клієнта, або None."""
    with db() as conn:
        return conn.execute(
            "SELECT * FROM bookings WHERE chat_id=? AND status='new' "
            "AND slot >= ? ORDER BY slot LIMIT 1",
            (chat_id, now().isoformat(timespec="minutes"))).fetchone()


def booking_of(bid):
    with db() as conn:
        return conn.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()


def rule_stop(chat_id, d):
    """Останній погляд перед записом: година ще вільна і в клієнта не забагато записів. True — зупинили."""
    if stopped():
        clear_state(chat_id)
        send(chat_id, STOP_SAY + tel_tail() + ".", remove_keyboard=True)
        return True
    slot = d.get("slot") or ""
    if d.get("service_id") and slot not in [
            x for x, _ in free_times(slot[:10], d.get("master_id", ""), d["service_id"], lead=0)]:
        d["day"], d["ym"] = slot[:10], slot[:7]
        set_state(chat_id, "time", d)
        send(chat_id, "Цю годину щойно зайняли. Оберіть, будь ласка, іншу.", remove_keyboard=True)
        screen_times(chat_id, None, d)
        return True
    lim, kab = int(CFG.get("max_active") or 0), kab_mod()
    if lim and kab:
        with db() as conn:
            n = kab.active_count(conn, d.get("phone"), now().isoformat(timespec="minutes"))
        if n >= lim:
            clear_state(chat_id)
            send(chat_id, "На цей номер уже є %s. Щоб додати ще один, зателефонуйте нам%s." % (kab.rec_n(lim), tel_tail()),
                 remove_keyboard=True)
            send(chat_id, "Ваші записи — у меню.", inline([[btn("← Меню", "act:menu")]]))
            return True
    return False


def tel_tail():
    """«: +380…» — телефон закладу з опублікованої сторінки, або порожньо."""
    try:
        d = norm_phone((json.loads(setting("page_pub") or "{}") or {}).get("phone"))
    except (ValueError, AttributeError):
        d = ""
    return ": +380" + d if len(d) == 9 else ""


def late_cancel(chat_id, row):
    """Клієнт скасовує запізно — пояснюємо й просимо подзвонити. True — не скасовуємо."""
    at, h = parse_dt(row["slot"]), slots.cancel_hours(CFG)
    if at is None or at - now() >= timedelta(hours=h):
        return False
    if at <= now():
        send(chat_id, "Цей візит уже минув, скасовувати нічого не треба.", inline([[btn("← Меню", "act:menu")]]))
        return True
    send(chat_id, "До візиту менше ніж %d %s. Скасування недоступне.\n\n"
                  "Якщо є потреба скасувати запис, зателефонуйте нам%s."
         % (h, "годину" if h == 1 else "години" if h < 5 else "годин", tel_tail()),
         inline([[btn("Контакти", "act:contacts")], [btn("← Меню", "act:menu")]]))
    return True


def confirm(chat_id, d, username, tg_name=""):
    if rule_stop(chat_id, d):
        return
    apply_discount(d)
    bid = save_booking(d, chat_id, username, tg_name)
    lines = ["<b>Записали.</b>", "",
             "Послуга: %s" % d.get("service_name")]
    if d.get("master_name"):
        lines.append("Майстер: %s" % d["master_name"])
    if d.get("price"):
        if d.get("discount") and d.get("price_full"):
            lines.append("Ціна: <s>%s</s> %s  <b>−%d%%</b>"
                         % (d["price_full"], d["price"], d["discount"]))
        else:
            lines.append("Ціна: %s" % d["price"])
    lines += ["Коли: %s" % pretty_slot(d.get("slot", "")),
              "Ім'я: %s" % d.get("name"),
              "Телефон: %s" % d.get("phone")]
    if d.get("discount"):
        lines += ["", "Знижка постійного клієнта — %d%%." % d["discount"]]
    lines += ["",
              "Номер запису #%d. Якщо плани зміняться — надішліть /skasuvaty." % bid]
    send(chat_id, "\n".join(lines), remove_keyboard=True)
    clear_state(chat_id)
    ask_payment(chat_id, bid, d)

    note = ["<b>Новий запис #%d</b>" % bid, d.get("service_name", "")]
    if d.get("master_name"):
        note.append("Майстер: %s" % d["master_name"])
    if d.get("discount"):
        note.append("Ціна: %s замість %s (знижка %d%%)"
                    % (d.get("price"), d.get("price_full"), d["discount"]))
    note += [pretty_slot(d.get("slot", "")),
             "%s · %s" % (d.get("name"), d.get("phone")),
             "@%s" % (username or "без username")]
    if d.get("comment"):
        note.append(esc_html(d["comment"]))
    if d.get("for") == "other":
        note.append("<i>Записав %s</i>" % ("@" + username if username
                                           else "клієнт із бази"))
    notify("\n".join(note), client_chat=chat_id, booking_id=bid, kind="new", row=booking_of(bid))
    sheet_send(bid, "Новий запис")
    return bid


# --------------------------------------------------------------------------
# Обробка подій
# --------------------------------------------------------------------------

PHONE_RE = re.compile(r"[\d\+][\d\s\-\(\)]{8,}")


def claim_link(token):
    """Посилання, яким працівник передає запис клієнту."""
    me = setting("bot_username")
    return ("https://t.me/%s?start=p-%s" % (me, token)) if me and token else ""


NTF_SAY = {"new": "нові записи", "cancel": "скасування", "move": "перенесення", "pay": "оплати", "low": "низькі оцінки"}


def staff_join(chat_id, code, user):
    """«Почати» за посиланням із кабінету: запамʼятовуємо, куди писати цьому працівникові."""
    global _LINKS
    import staff
    with db() as conn:
        p = staff.tg_join(conn, code, chat_id, (user or {}).get("username") or (user or {}).get("first_name") or "")
    if not p:
        send(chat_id, "Посилання вже не діє. Відкрийте в кабінеті «Сповіщення» і натисніть «Підключити Telegram» ще раз.")
        return
    _LINKS = (0.0, [])
    mine = any(m.get("id") == p["id"] for m in masters())
    send(chat_id, "<b>Сповіщення підключено.</b>\n%s\n%s\nЩо саме надсилати, вирішуєте в кабінеті: «Сповіщення»."
         % (esc_html(p["name"] or ""), ("Сюди приходитимуть ваші нові записи, скасування й перенесення"
            if p["role"] == "master" else "Сюди приходитимуть записи, скасування, оплати й низькі оцінки закладу")
            + (", а щоранку о 8:00 — список на день." if mine else ".")))


_last_day_tick = 0


def day_tick(force=False):
    """Щоранку о 8:00 кожному майстрові — його записи на сьогодні. Немає записів — не турбуємо."""
    global _last_day_tick
    if not force and time.time() - _last_day_tick < 60:
        return 0
    _last_day_tick = time.time()
    n, sent = now(), 0
    day = n.date().isoformat()
    if not 8 <= n.hour < 11 or setting("day_sent") == day:
        return 0
    set_setting("day_sent", day)
    for s in staff_links():
        if "day" in (s["ntf"] or "").split() or not any(m.get("id") == s["id"] for m in masters()):
            continue
        with db() as conn:
            rows = conn.execute("SELECT * FROM bookings WHERE status='new' AND master_id=? AND slot >= ? AND slot < ? ORDER BY slot",
                                (s["id"], day, day + "T99")).fetchall()
        if rows:
            k = len(rows)
            send(s["tg_chat"], "<b>Сьогодні %s: %d %s</b>\n%s" % (
                pretty_slot(day + "T00:00").split(",")[0], k,
                "запис" if k % 10 == 1 and k % 100 != 11 else "записи" if k % 10 in (2, 3, 4) and k % 100 not in (12, 13, 14) else "записів",
                "\n".join("%s  %s · %s" % (r["slot"][11:16], esc_html(r["name"] or "Клієнт"), esc_html(r["service"] or "")) for r in rows)))
            sent += 1
    return sent


def open_claim(chat_id, token, user):
    """Клієнт відкрив бота за посиланням на свій запис.

    До цього моменту бот не міг йому написати: людина з ботом не
    спілкувалась. Тепер привʼязуємо запис до її чату — і працюють
    і нагадування, і оплата, і «мій запис».
    """
    with db() as conn:
        row = conn.execute("SELECT * FROM bookings WHERE claim=?"
                           " AND status='new'", (token,)).fetchone()
    if not row:
        return False
    with db() as conn:
        conn.execute("UPDATE bookings SET chat_id=?, claim=NULL,"
                     " username=COALESCE(NULLIF(username,''), ?) WHERE id=?",
                     (chat_id, (user or {}).get("username") or "", row["id"]))
        row = conn.execute("SELECT * FROM bookings WHERE id=?",
                           (row["id"],)).fetchone()

    lines = ["<b>Ваш запис у %s</b>" % CFG.get("business", "нас"), "",
             row["service"] or ""]
    if row["master_name"]:
        lines.append("Майстер: %s" % row["master_name"])
    if row["price"]:
        lines.append("Вартість: %s" % row["price"])
    lines += [pretty_slot(row["slot"] or ""), "",
              "Імʼя: %s" % (row["name"] or ""),
              "Телефон: %s" % (row["phone"] or "")]
    send(chat_id, "\n".join(lines))

    d = {"service_name": row["service"], "master_name": row["master_name"],
         "slot": row["slot"], "price": row["price"]}
    if (row["deposit"] or 0) > 0 and not row["paid"] and not row["pay_said"]:
        if ask_payment(chat_id, row["id"], d, amount=row["deposit"],
                       forced=True):
            return True
        # Передоплату призначили, а реквізитів у налаштуваннях немає —
        # обіцяти клієнту нічого не можна, тому кажемо правду і штовхаємо
        # працівників дописати реквізити.
        send(chat_id, "Передоплата: <b>%s</b>\nРеквізити для оплати "
                      "надішле майстер у цьому чаті." % money(row["deposit"]),
             inline([[btn("Мій запис", "act:mybooking")], [btn("← Меню", "act:menu")]]))
        for target in team_chats():
            send(target, "Запис #%d: передоплата %s, але реквізитів у "
                         "налаштуваннях немає — клієнту нема куди платити. "
                         "Додайте картку чи посилання в payment." %
                 (row["id"], money(row["deposit"])))
        return True
    send(chat_id, ("Нагадаємо про візит тут. " if slots.rem_rules(CFG)["on"] else "") + "Якщо плани зміняться — /skasuvaty.",
         inline([[btn("Мій запис", "act:mybooking")], [btn("← Меню", "act:menu")]]))
    return True


def parse_slot_link(payload):
    """Розібрати «t-0-202611271130» з посилання календаря вільних годин.

    Майстра передаємо номером у списку, а не його id: id буває кирилицею
    чи з пробілом, а Telegram пускає в посилання лише латиницю, цифри,
    дефіс і підкреслення.
    """
    parts = (payload or "").split("-")
    if len(parts) != 3 or parts[0] != "t":
        return None, None
    who, when = parts[1], parts[2]
    if len(when) != 12 or not when.isdigit():
        return None, None
    try:
        slot = datetime(int(when[0:4]), int(when[4:6]), int(when[6:8]),
                        int(when[8:10]), int(when[10:12]))
    except ValueError:
        return None, None
    # час у базі зберігається з поясом — інакше він не збігся б із сіткою
    if tz():
        slot = slot.replace(tzinfo=tz())
    m = None
    if has_masters():
        if not who.isdigit() or int(who) >= len(masters()):
            return None, None
        m = masters()[int(who)]
    return m, slot.isoformat(timespec="minutes")


def screen_services_for_slot(chat_id, d, message_id=None):
    """Клієнт уже обрав годину — лишилось спитати, на що саме він іде."""
    head = "<b>%s</b>" % pretty_slot(d["slot_wanted"])
    if d.get("master_name"):
        head += " · " + d["master_name"]
    rows = []
    for sv in offered_services():
        if d.get("master_id"):
            m = master_by_id(d["master_id"])
            if m and not master_does(m, sv["id"]):
                continue
        label = sv["name"]
        dur = human_duration(duration_of(sv["id"]))
        if dur:
            label += " · ~" + dur
        p = price_of(sv["id"], master_by_id(d["master_id"])
                     if d.get("master_id") else None)
        if p:
            label += " — " + p
        rows.append([btn(label, "wsvc:" + sv["id"])])
    if not rows:
        send(chat_id, "На цю годину зараз немає доступних послуг.",
             inline([[btn("Записатися", "act:book")],
                     [btn("← Меню", "act:menu")]]))
        return
    rows.append([btn("← Інший час", "act:book")])
    set_state(chat_id, "wslot", d)
    text = head + "\n\nОберіть послугу — і я одразу займу цю годину."
    if message_id:
        show(chat_id, message_id, text, inline(rows))
    else:
        send(chat_id, text, inline(rows))


def open_slot_from_link(chat_id, payload):
    """Вхід у запис з календаря вільних годин."""
    m, slot = parse_slot_link(payload)
    if slot is None:
        return False
    d = {"slot_wanted": slot, "day": slot[:10], "ym": slot[:7]}
    if m:
        d["master_id"] = m["id"]
        d["master_name"] = m["name"]
    screen_services_for_slot(chat_id, d)
    return True


def start_time_step(chat_id, message_id, d):
    set_state(chat_id, "day", d)
    screen_days(chat_id, message_id, d)


BOOKING = ("svc:", "mbook:", "msvc:", "wsvc:", "cal:", "day:", "time:", "who:", "mst:", "data:")
STOP_SAY = "Запис тимчасово призупинено. Зателефонуйте нам"
GONE_SAY = "Цей бот більше не працює."


def stopped():
    return bool(slots.zone(CFG).get("stop"))


def killed():
    return bool(slots.zone(CFG).get("kill"))


def handle_callback(cq):
    chat_id = cq["message"]["chat"]["id"]
    message_id = cq["message"]["message_id"]
    # Повідомлення з фото не можна перемалювати як текст: шлемо нове.
    if cq["message"].get("photo"):
        message_id = None
    data = cq.get("data", "")
    call("answerCallbackQuery", callback_query_id=cq["id"])
    if killed():
        send(chat_id, GONE_SAY)
        return
    if stopped() and (data == "act:book" or data.startswith(BOOKING)):
        clear_state(chat_id)
        show(chat_id, message_id, STOP_SAY + tel_tail() + ".", inline([[btn("Контакти", "act:contacts")], [btn("← Меню", "act:menu")]]))
        return
    step, d = get_state(chat_id)

    if data == "act:menu":
        screen_menu(chat_id, message_id)

    elif data == "act:mybooking":
        screen_my_booking(chat_id, message_id)

    elif data == "act:book":
        screen_services(chat_id, message_id)

    elif data == "act:prices":
        screen_prices(chat_id, message_id)

    elif data == "act:masters":
        screen_masters_list(chat_id, message_id)

    elif data == "act:contacts":
        show(chat_id, message_id, CFG.get("contacts", "Контакти не вказані."),
             inline([[btn("← Назад", "act:menu")]]))

    elif data == "act:ask":
        set_state(chat_id, "question", {})
        show(chat_id, message_id,
             "Напишіть запитання одним повідомленням — передамо адміністратору.",
             inline([[btn("← Передумав", "act:menu")]]))

    elif data.startswith("mcard:"):
        screen_master_card(chat_id, message_id, data[6:])

    elif data.startswith("mbook:"):
        screen_master_services(chat_id, message_id, data[6:])

    elif data.startswith("msvc:"):
        _, mid, sid = data.split(":", 2)
        m, s = master_by_id(mid), service_by_id(sid)
        if not m or not s:
            screen_menu(chat_id, message_id)
            return
        d = {"service_id": sid, "service_name": s["name"],
             "master_id": mid, "master_name": m["name"],
             "price": price_of(sid, m), "minutes": duration_of(sid, m)}
        start_time_step(chat_id, message_id, d)

    elif data.startswith("wsvc:"):
        sid = data[5:]
        sv = service_by_id(sid)
        want = d.get("slot_wanted")
        if not sv or not want:
            screen_menu(chat_id, message_id)
            return
        mid = d.get("master_id", "")
        free = [iso for iso, _ in free_times(want[:10], mid, sid)]
        if want not in free:
            # поки людина обирала послугу, годину могли зайняти; буває й так,
            # що послуга довша за вільний проміжок
            d2 = {"service_id": sid, "service_name": sv["name"],
                  "minutes": duration_of(sid, master_by_id(mid) if mid else None), "day": want[:10],
                  "ym": want[:7]}
            if mid:
                m = master_by_id(mid)
                d2["master_id"] = mid
                d2["master_name"] = m["name"] if m else ""
                d2["price"] = price_of(sid, m)
            else:
                d2["price"] = price_of(sid)
            set_state(chat_id, "time", d2)
            send(chat_id, "Цю годину вже зайняли або вона закоротка для "
                          "«%s». Ось що лишилось вільного того дня."
                 % sv["name"])
            screen_times(chat_id, None, d2)
            return
        m = master_by_id(mid) if mid else None
        d.update({"service_id": sid, "service_name": sv["name"],
                  "minutes": duration_of(sid, m), "slot": want,
                  "price": price_of(sid, m)})
        show(chat_id, message_id, "<b>%s</b>%s\n%s"
             % (sv["name"], (" · " + d["master_name"])
                if d.get("master_name") else "", pretty_slot(want)))
        after_slot(chat_id, None, d)

    elif data == "who:self":
        if not d.get("slot"):
            screen_menu(chat_id, message_id)
            return
        d["for"] = "self"
        d["name"] = d.get("last_name", "")
        d["phone"] = d.get("last_phone", "")
        if not d["name"] or not d["phone"]:
            set_state(chat_id, "name", d)
            ask_name(chat_id)
            return
        screen_mydata(chat_id, message_id, d)

    elif data == "who:other":
        if not d.get("slot"):
            screen_menu(chat_id, message_id)
            return
        d["for"] = "other"
        set_state(chat_id, "name", d)
        show(chat_id, message_id, "Записуємо іншу людину.")
        send(chat_id, "Як її звати? Напишіть ім'я.",
             inline([[btn("← Скасувати запис", "act:menu")]]))

    elif data == "data:ok":
        if not d.get("slot") or not d.get("phone"):
            screen_menu(chat_id, message_id)
            return
        show(chat_id, message_id, "Дані підтверджено.")
        fr = cq.get("from") or {}
        confirm(chat_id, d, fr.get("username", ""),
                " ".join(x for x in (fr.get("first_name"), fr.get("last_name")) if x))

    elif data == "data:edit":
        if not d.get("slot"):
            screen_menu(chat_id, message_id)
            return
        d["for"] = "self"
        set_state(chat_id, "name", d)
        show(chat_id, message_id, "Добре, запишемо наново.")
        ask_name(chat_id)

    elif data.startswith("svc:"):
        s = service_by_id(data[4:])
        if not s:
            screen_menu(chat_id, message_id)
            return
        d = {"service_id": s["id"], "service_name": s["name"],
             "minutes": duration_of(s["id"])}
        if has_masters():
            set_state(chat_id, "master", d)
            screen_masters_for_service(chat_id, message_id, d)
        else:
            d["price"] = price_of(s["id"])
            start_time_step(chat_id, message_id, d)

    elif data.startswith("mst:"):
        m = master_by_id(data[4:])
        if not m or not d.get("service_id"):
            screen_menu(chat_id, message_id)
            return
        d["master_id"] = m["id"]
        d["master_name"] = m["name"]
        d["price"] = price_of(d["service_id"], m)
        d["minutes"] = duration_of(d["service_id"], m)
        start_time_step(chat_id, message_id, d)

    elif data == "nop":
        pass

    elif data.startswith("paid:"):
        bid = int(data[5:])
        row = booking_of(bid)
        if not row or row["chat_id"] != chat_id:
            return
        if row["paid"]:
            send(chat_id, "Цей запис уже позначено оплаченим.")
            return
        if row["status"] != "new":
            send(chat_id, "Цей запис уже знято. Якщо ви переказали гроші — зателефонуйте нам%s." % tel_tail(),
                 inline([[btn("Записатися", "act:book")], [btn("Контакти", "act:contacts")]]))
            return
        if row["rec_ask"]:
            send(chat_id, "Заклад просить квитанцію. Прикріпіть її сюди: файл із банку або скрін екрана.")
            return
        said(bid)
        show(chat_id, message_id,
             "Дякуємо. Передали адміністратору — щойно побачить надходження, "
             "підтвердить оплату.")
        ask_team_paid(row, chat_id)

    elif data == "wbsend":
        if chat_id not in team_chats():
            return
        show(chat_id, message_id, "Розсилаю…")
        n = winback_send()
        send(chat_id, "Надіслано: <b>%d</b>." % n)

    elif data.startswith("fb:"):
        _, bid, stars = data.split(":")
        row = booking_of(int(bid))
        if not row or row["chat_id"] != chat_id or not 1 <= int(stars) <= 5:
            return
        if row["rating"]:                    # другий дотик по старому повідомленню
            show(chat_id, message_id, "Вашу оцінку вже записали. Дякуємо!", inline([[btn("← Меню", "act:menu")]]))
            return
        row = save_rating(int(bid), int(stars))
        if row:
            thanks_for_rating(chat_id, message_id, row, int(stars))

    elif data.startswith("miss:"):
        row = booking_of(int(data[5:])) if chat_id in team_chats() else None
        if row and row["status"] == "new":
            with db() as conn:
                conn.execute("UPDATE bookings SET miss=1-IFNULL(miss,0) WHERE id=?", (row["id"],))
            miss_refresh(row["slot"][:10])

    elif data.startswith("revhide:") or data.startswith("revshow:"):
        if chat_id not in team_chats():
            return
        bid, hide = int(data[8:]), data.startswith("revhide:")
        with db() as conn:
            conn.execute("UPDATE bookings SET text_hide=? WHERE id=?", (1 if hide else 0, bid))
        row = booking_of(bid)
        if row:
            edit(chat_id, message_id, "<b>Відгук: %s з 5</b>\n%s\n\n%s\n\n<i>%s</i>"
                 % (row["rating"], visit_line(row), esc_html(row["rating_text"] or ""),
                    "Текст сховано. Оцінка на сайті лишилась." if hide else "Текст знову видно на сайті."),
                 inline([[btn("Показати текст" if hide else "Сховати текст на сайті",
                              ("revshow:%d" if hide else "revhide:%d") % bid)]]))

    elif data == "nomail":
        with db() as conn:
            conn.execute("INSERT OR REPLACE INTO optout(chat_id, since)"
                         " VALUES(?,?)",
                         (chat_id, now().isoformat(timespec="seconds")))
        show(chat_id, message_id,
             "Готово, більше не писатимемо. Записатись можна будь-коли — /start")

    elif data.startswith("payok:"):
        if chat_id not in team_chats():
            return
        bid = int(data[6:])
        before = booking_of(bid)
        if not before:
            show(chat_id, message_id, "Запис не знайдено.")
            return
        if before["paid"]:
            # Хтось уже встиг: кнопки прибираємо, другого разу не зараховуємо.
            close_pay_buttons(bid, "Оплату запису #%d вже підтверджено." % bid)
            return
        if before["status"] != "new":
            close_pay_buttons(bid, "Запис #%d уже знято або скасовано. Якщо гроші надійшли — поверніть їх "
                                   "або запишіть клієнта ще раз." % bid)
            return
        if not take_paid(bid):               # тієї ж миті натиснули в кабінеті
            close_pay_buttons(bid, "Оплату запису #%d вже підтверджено." % bid)
            return
        mark_paid(bid, by_admin=True)
        close_pay_buttons(bid, "Оплату запису #%d підтвердив %s."
                          % (bid, who(cq.get("from") or {})))

    elif data.startswith("payno:"):
        if chat_id not in team_chats():
            return
        bid = int(data[6:])
        row = booking_of(bid)
        if not row:
            show(chat_id, message_id, "Запис не знайдено.")
            return
        if row["paid"]:
            close_pay_buttons(bid, "Оплату запису #%d вже підтверджено." % bid)
            return
        if row["status"] != "new" or not pay_reject(row):
            close_pay_buttons(bid, "Запис #%d уже змінили в кабінеті." % bid)
            return
        close_pay_buttons(bid, "Запис #%d: %s просить у клієнта квитанцію."
                          % (bid, who(cq.get("from") or {})))

    elif data.startswith("willcome:"):
        bid = int(data[9:])
        row = booking_of(bid)
        if not row or row["chat_id"] != chat_id:
            return
        if row["status"] != "new":
            show(chat_id, message_id, "Цей запис уже скасовано.", inline([[btn("Записатися", "act:book")]]))
            return
        with db() as conn:
            conn.execute("UPDATE bookings SET sure=1 WHERE id=?", (bid,))
        show(chat_id, message_id, "Дякуємо, чекаємо вас %s." % pretty_slot(row["slot"]),
             inline([[btn("Мій запис", "act:mybooking")]]))

    elif data.startswith("unbook:"):
        bid = int(data[7:])
        row = booking_of(bid)
        if not row or row["chat_id"] != chat_id or row["status"] != "new":
            return
        if late_cancel(chat_id, row):
            return
        tail = cancel_own(row)
        show(chat_id, message_id, "Запис #%d скасовано, час звільнено.%s" % (bid, tail))
        notify("<b>Скасування #%d</b>\n%s\n%s%s"
               % (bid, row["service"], pretty_slot(row["slot"]), refund_note(row)),
               client_chat=chat_id, booking_id=bid, kind="cancel", row=row)
        sheet_send(bid, "Скасування")

    elif data.startswith("cal:"):
        if not d.get("service_id"):
            screen_menu(chat_id, message_id)
            return
        d["ym"] = data[4:]
        set_state(chat_id, "day", d)
        screen_days(chat_id, message_id, d, data[4:])

    elif data.startswith("day:"):
        if not d.get("service_id"):
            screen_menu(chat_id, message_id)
            return
        d["day"] = data[4:]
        d["ym"] = data[4:11]
        set_state(chat_id, "time", d)
        screen_times(chat_id, message_id, d)

    elif data.startswith("time:"):
        slot = data[5:]
        if not d.get("service_id"):
            screen_menu(chat_id, message_id)
            return
        if slot not in [x for x, _ in free_times(slot[:10], d.get("master_id", ""), d["service_id"])]:
            screen_times(chat_id, message_id, d)
            return
        d["slot"] = slot
        head = "<b>%s</b>" % d.get("service_name")
        if d.get("master_name"):
            head += " · " + d["master_name"]
        show(chat_id, message_id, head + "\n" + pretty_slot(slot))
        after_slot(chat_id, None, d)


def due_booking(chat_id):
    """Запис клієнта, за який чекаємо передоплату: спершу той, де просили квитанцію."""
    with db() as conn:
        return conn.execute("SELECT * FROM bookings WHERE chat_id=? AND status='new' AND slot >= ? AND deposit>0 AND IFNULL(paid,0)=0"
                            " ORDER BY rec_ask IS NULL, slot LIMIT 1", (chat_id, now().isoformat(timespec="minutes"))).fetchone()


def fetch_file(msg):
    """Фото чи документ із повідомлення → тимчасовий файл. Помилка — ValueError з текстом для клієнта."""
    doc = msg.get("document")
    if doc and not ((doc.get("mime_type") or "").startswith("image/") or doc.get("mime_type") == "application/pdf"):
        raise ValueError("Підходить фото, скрін (JPG, PNG) або PDF.")
    f = doc or msg["photo"][-1]
    if (f.get("file_size") or 0) > 10 * 1024 * 1024:
        raise ValueError("Файл завеликий: до 10 МБ.")
    info = call("getFile", file_id=f["file_id"])
    if not isinstance(info, dict) or not info.get("file_path"):
        raise ValueError("Не вдалося отримати файл. Надішліть його ще раз.")
    fd, path = tempfile.mkstemp(prefix="rec-")
    try:
        with os.fdopen(fd, "wb") as out, urllib.request.urlopen(
                "https://api.telegram.org/file/bot%s/%s" % (CFG["token"], urllib.parse.quote(info["file_path"])), timeout=60) as src:
            left = 10 * 1024 * 1024
            while left > 0:
                chunk = src.read(min(left, 1 << 16))
                if not chunk:
                    break
                out.write(chunk)
                left -= len(chunk)
    except OSError:                                  # у помилці може бути адреса з токеном — у журнал її не пишемо
        os.remove(path)
        raise ValueError("Не вдалося отримати файл. Надішліть його ще раз.")
    return path


def team_receipt(row, username=""):
    """Квитанція всім, хто вирішує щодо оплат: файл і під ним дві кнопки."""
    import media
    path = media.rec_path(os.path.dirname(HERE), os.path.basename(HERE), row["rec"] or "")
    blob = read_file(path) if path else None
    text = ("<b>Квитанція від клієнта</b>\nЗапис #%d · %s\n%s\n%s · %s%s\nПередоплата: %s"
            % (row["id"], row["service"], pretty_slot(row["slot"]), plain_name(row["name"]), row["phone"],
               ("\n@" + username) if username else "", money(row["deposit"] or 0)))
    kb = inline([[btn("Підтвердити оплату", "payok:%d" % row["id"])], [btn("Попросити іншу квитанцію", "payno:%d" % row["id"])]])
    tkey, client = new_tkey(), row["chat_id"] if (row["chat_id"] or 0) > 0 else None
    for chat in team_for("pay", row):
        if blob:
            pdf = path.endswith(".pdf")
            multipart("sendDocument" if pdf else "sendPhoto", {"chat_id": str(chat)},
                      {"document" if pdf else "photo": ("kvytanciya-%d%s" % (row["id"], path[-4:]), blob)})
        res = send(chat, text, kb)
        if isinstance(res, dict) and res.get("message_id"):
            remember_pay_msg(row["id"], chat, res["message_id"])
            if client:
                remember_thread(chat, res["message_id"], client, row["id"], tkey, text)


def handle_proof(chat_id, msg, username):
    """Клієнт надіслав квитанцію: файл або скрін. Зберігаємо її для кабінету й передаємо команді."""
    row = due_booking(chat_id)
    if not row:
        paid = active_booking(chat_id)
        send(chat_id, "Цей запис уже оплачено — надсилати нічого не треба." if paid and paid["deposit"] and paid["paid"] else
             "Дякуємо, але зараз цей файл нема до чого прикласти. Якщо це про оплату — відкрийте свій запис у меню.",
             inline([[btn("← Меню", "act:menu")]]))
        return
    import media
    path = None
    try:
        path = fetch_file(msg)
        fn = media.save_receipt(os.path.dirname(HERE), os.path.basename(HERE), path)
    except ValueError as e:
        send(chat_id, str(e))
        return
    finally:
        if path and os.path.exists(path):
            os.remove(path)
    with db() as conn:
        ok = kab_mod().take_receipt(conn, row["id"], fn, now().isoformat(timespec="seconds"))
    old = media.rec_path(os.path.dirname(HERE), os.path.basename(HERE), (row["rec"] or "") if ok else fn)
    if old and os.path.exists(old):
        os.remove(old)
    if not ok:
        send(chat_id, "Цей запис уже змінили. Відкрийте його в меню.", inline([[btn("Мій запис", "act:mybooking")]]))
        return
    close_pay_buttons(row["id"], "Запис #%d: клієнт надіслав квитанцію." % row["id"])
    send(chat_id, "<b>Отримали.</b> Перевіримо надходження й підтвердимо оплату. Час за вами.",
         inline([[btn("Мій запис", "act:mybooking")]]))
    team_receipt(booking_of(row["id"]), username)


def esc_html(text):
    return (str(text or "").replace("&", "&amp;")
            .replace("<", "&lt;").replace(">", "&gt;"))


def plain_name(text):
    """Імʼя як звичайний текст, без випадкових посилань.

    Telegram сам робить посиланням усе, що схоже на адресу, і нік
    «di.ma» перетворюється на сайт у Марокко. Ставимо між крапкою
    й наступною літерою невидимий знак — текст виглядає так само,
    а розпізнавач адреси вже не спрацьовує.
    """
    return re.sub(r"\.(?=\w)", ".\u2060", esc_html(text))


def who_answered(user):
    """Як підписати того, хто відповів клієнту.

    Клікабельним лишаємо тільки нік: він веде в чат із людиною.
    """
    name = plain_name(((user or {}).get("first_name") or "").strip())
    un = (user or {}).get("username")
    link = ('<a href="https://t.me/%s">@%s</a>' % (un, esc_html(un))) if un else ""
    if name and link:
        return "%s (%s)" % (name, link)
    return link or name or "хтось із команди"


def answer_client(from_chat, reply_msg, text, user):
    """Відповідь на запитання клієнта — звідки б її не написали.

    Працює однаково в робочій групі і в особистому чаті власника.
    Решті команди показуємо, що на це запитання вже відповіли, —
    інакше двоє пишуть клієнту одне й те саме.
    """
    client, _bid, tkey = thread_client(from_chat, (reply_msg or {}).get("message_id"))
    if not client:
        return False
    if not text:
        send(from_chat, "Відповідь клієнту поки що тільки текстом.",
             reply_to=(reply_msg or {}).get("message_id"))
        return True
    ok = send(client, "<b>Відповідь від %s</b>\n\n%s"
              % (CFG.get("business", "нас"), text),
              inline([[btn("← Меню", "act:menu")]]))
    if not ok:
        send(from_chat, "Не вдалося надіслати — можливо, клієнт заблокував бота.",
             reply_to=(reply_msg or {}).get("message_id"))
        return True

    # Переписуємо саме запитання, а не шлемо окреме повідомлення:
    # інакше в групі накопичуються службові рядки, а підказка
    # «відповідайте на це повідомлення» лишається висіти неправдою.
    mark = "<i>✓ Відповів(ла) %s</i>" % who_answered(user)
    copies = thread_copies(tkey) or [(from_chat,
                                      (reply_msg or {}).get("message_id"),
                                      None)]
    for chat, mid, old in copies:
        if not mid:
            continue
        if old and ASK_HINT in old:
            fresh = old.replace(ASK_HINT, mark)
        elif old:
            fresh = old + "\n\n" + mark
        else:
            fresh = None
        if fresh is None or not edit(chat, mid, fresh):
            send(chat, mark, reply_to=mid)
        else:
            with db() as conn:
                conn.execute("UPDATE threads SET text=? WHERE chat_id=?"
                             " AND message_id=?", (fresh, chat, mid))
    return True


def is_group_boss(chat_id, user_id):
    """Чи має ця людина право підключати групу."""
    if not user_id:
        return False
    if user_id in CFG.get("admin_ids", []):
        return True
    m = call("getChatMember", chat_id=chat_id, user_id=user_id)
    return isinstance(m, dict) and m.get("status") in ("creator", "administrator")


def who(user):
    """Як назвати людину з команди в повідомленні."""
    name = (user.get("first_name") or "").strip()
    if user.get("username"):
        return "%s (@%s)" % (name, user["username"]) if name else "@" + user["username"]
    return name or "хтось із команди"


def handle_group(msg):
    """Повідомлення з робочої групи.

    Telegram показує боту в групі лише команди і відповіді на його власні
    повідомлення — цього саме достатньо: підключити групу і відповісти
    клієнту. Читати все підряд бот не може і не повинен.
    """
    chat_id = msg["chat"]["id"]
    user = msg.get("from") or {}
    text = (msg.get("text") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text else ""
    if cmd:
        print("група %s: %s" % (chat_id, cmd))

    if cmd in ("/grupa", "/start"):
        if not is_group_boss(chat_id, user.get("id")):
            send(chat_id, "Підключити групу може лише її адміністратор.")
            return
        if group_id() == chat_id:
            # Інструкція потрібна один раз. Далі вона лише засмічує групу.
            send(chat_id, "<b>Групу вже підключено.</b>\n\n"
                          "Відключити: /vidkluchyty")
            return
        set_setting("group_id", chat_id)
        send(chat_id,
             "<b>Групу підключено.</b>\n\n"
             "Сюди приходитимуть нові записи, скасування, оплати і запитання.\n"
             "• Оплату підтверджуйте кнопкою просто тут.\n"
             "• Щоб відповісти клієнту — відповідайте на повідомлення бота, "
             "і текст піде йому в особисті.\n\n"
             "Відключити: /vidkluchyty")
        if miniapp_url():
            pin_schedule(chat_id, "<b>Розклад закладу</b>\n\n"
             "Усі записи в одному місці: місяць, окремий день і кожен "
             "майстер своєю колонкою. Видно вільні вікна й зайняті години.\n"
             "Дотик по запису — клієнт, телефон, послуга та стан оплати.\n\n"
             "Оновлюється сам, щойно хтось записався або скасував.")
        return

    if cmd == "/vidkluchyty":
        if not is_group_boss(chat_id, user.get("id")):
            return
        set_setting("group_id", 0)
        send(chat_id, "Групу відключено. Сповіщення сюди більше не йдуть.")
        return

    if cmd == "/rozklad":
        if not pin_schedule(chat_id, "<b>Розклад закладу</b>\n\n"
             "Усі записи в одному місці: місяць, окремий день і кожен "
             "майстер своєю колонкою. Видно вільні вікна й зайняті години.\n"
             "Дотик по запису — клієнт, телефон, послуга та стан оплати.\n\n"
             "Оновлюється сам, щойно хтось записався або скасував."):
            send(chat_id, "Для груп потрібне пряме посилання на застосунок.\n"
                          "Створіть його в BotFather командою /newapp і впишіть "
                          "у config.json як <code>miniapp_link</code>.")
        return

    reply = msg.get("reply_to_message") or {}
    if reply:
        answer_client(chat_id, reply, text, user)


def handle_my_chat_member(upd):
    """Бота щойно додали в групу — підказуємо, що робити далі."""
    chat = upd.get("chat") or {}
    if chat.get("type") not in ("group", "supergroup"):
        return
    status = ((upd.get("new_chat_member") or {}).get("status") or "")
    if status not in ("member", "administrator"):
        return
    if group_id() == chat.get("id"):
        return
    send(chat["id"], "Вітаю. Щоб сюди приходили записи й оплати, "
                     "адміністратор групи має написати /grupa")


def handle_message(msg):
    chat_id = msg["chat"]["id"]
    kind = (msg.get("chat") or {}).get("type")
    if kind in ("group", "supergroup"):
        handle_group(msg)
        return
    if kind == "channel":
        print("канал %s: бот у каналі не працює" % chat_id)
        return
    if killed():
        send(chat_id, GONE_SAY)
        return
    username = msg.get("from", {}).get("username", "")
    text = (msg.get("text") or "").strip()
    contact = msg.get("contact")

    paid = msg.get("successful_payment")
    if paid:
        payload = paid.get("invoice_payload", "")
        if payload.startswith("booking:"):
            mark_paid(int(payload.split(":", 1)[1]))
        return
    if msg.get("photo") or msg.get("document"):
        handle_proof(chat_id, msg, username)
        return

    step, d = get_state(chat_id)
    is_admin = chat_id in team_chats() or any(s["tg_chat"] == chat_id for s in staff_links())

    # Власник відповів прямо в себе в чаті з ботом, а не в групі.
    reply = msg.get("reply_to_message")
    if reply and is_admin and answer_client(chat_id, reply, text,
                                            msg.get("from")):
        return

    if text.startswith("/start "):
        payload = text.split(None, 1)[1].strip()
        if payload.startswith("p-") and open_claim(chat_id, payload[2:],
                                                   msg.get("from")):
            return
        if payload.startswith("s-"):            # працівник підключає особисті сповіщення
            staff_join(chat_id, payload[2:], msg.get("from"))
            return
        if open_slot_from_link(chat_id, payload):
            return
        if payload == "ask":                    # «Поставити запитання» на сайті — одразу режим питання
            reset_menu_button(chat_id)
            set_state(chat_id, "question", {})
            send(chat_id, "Напишіть запитання одним повідомленням — передамо адміністратору, відповідь прийде сюди.",
                 keyboard=inline([[btn("← Передумав", "act:menu")]]))
            return

    if text in ("/start", "/menu"):
        reset_menu_button(chat_id)
        if chat_id in staff_ids():
            publish_admin_commands(chat_id)
        screen_menu(chat_id, cover=True)
        return

    if text == "/id":
        send(chat_id, "Ваш chat_id: <code>%d</code>\n"
                      "Впишіть його в admin_ids у config.json." % chat_id)
        return

    if text == "/kabinet":
        send_kabinet(chat_id)
        return

    if text == "/skasuvaty":
        with db() as conn:
            rows = conn.execute(
                "SELECT * FROM bookings "
                "WHERE chat_id=? AND status='new' AND slot >= ? ORDER BY slot LIMIT 10",
                (chat_id, now().isoformat(timespec="minutes"))).fetchall()
        if not rows:
            send(chat_id, "Активних записів нема.")
            return
        if len(rows) > 1:                    # записів кілька — хай людина сама вкаже, який
            send(chat_id, "Який запис скасувати?",
                 inline([[btn("%s · %s" % (pretty_slot(x["slot"]), x["service"]), "unbook:%d" % x["id"])] for x in rows]
                        + [[btn("← Меню", "act:menu")]]))
            return
        row = rows[0]
        if late_cancel(chat_id, row):
            return
        tail = cancel_own(row)
        send(chat_id, "Запис #%d скасовано. Час звільнено.%s" % (row["id"], tail))
        notify("<b>Скасування #%d</b>\n%s%s\n%s%s"
               % (row["id"], row["service"],
                  (" · " + row["master_name"]) if row["master_name"] else "",
                  pretty_slot(row["slot"]), refund_note(row)),
               client_chat=chat_id, booking_id=row["id"], kind="cancel", row=row)
        sheet_send(row["id"], "Скасування")
        return

    if step == "fb_text" and text:
        if not text.startswith("/") and time.time() - (d.get("at") or 0) < 6 * 3600:
            save_comment(chat_id, d.get("bid"), text)
            return
        clear_state(chat_id)                 # команда або минуло багато часу — це вже не відгук

    if text.split("@")[0].lower() in ("/vilni", "/вільні"):
        fb = free_button()
        if not fb:
            send(chat_id, "Календар вільних годин не підключено.")
            return
        send(chat_id, "<b>Вільні години</b>\n\nКалендар на місяць уперед: "
                      "видно, які дні ще відкриті, а дотик по дню показує "
                      "вільні години кожного майстра.", inline([[fb]]))
        return

    if text.split("@")[0].lower() in ("/rozklad", "/розклад"):
        if chat_id not in staff_ids():
            fb = free_button()
            send(chat_id, "Розклад із записами відкритий власнику закладу, "
                          "майстри дивляться його в робочій групі.\n\n"
                          "Ось календар вільних годин." if fb else
                          "Розклад відкритий власнику закладу. "
                          "Майстри дивляться його в робочій групі.",
                 inline([[fb]]) if fb else None)
            return
        send_schedule(chat_id)
        return

    if text == "/splyachi" and is_admin:
        if not wb_cfg():
            send(chat_id, "Повернення сплячих вимкнене: у config.json "
                          "немає <code>winback.enabled</code>.")
            return
        people = sleeping_clients()
        if not people:
            send(chat_id, "Сплячих нема: усі або були нещодавно, "
                          "або вже мають запис попереду.")
            return
        send(chat_id, "Знайшов <b>%d</b> клієнтів, які давно не були "
                      "і не мають запису.\nНадіслати їм запрошення?" % len(people),
             inline([[btn("Надіслати", "wbsend")],
                     [btn("Не треба", "act:menu")]]))
        return

    if text == "/vidhuky" and is_admin:
        with db() as conn:
            rows = conn.execute(
                "SELECT rating, COUNT(*) c FROM bookings WHERE rating IS NOT NULL"
                " GROUP BY rating ORDER BY rating DESC").fetchall()
            bad = conn.execute(
                "SELECT id, rating, name, service, rating_text FROM bookings"
                " WHERE rating <= 3 AND rating_text IS NOT NULL"
                " ORDER BY id DESC LIMIT 5").fetchall()
        if not rows:
            send(chat_id, "Оцінок поки немає.")
            return
        total = sum(r["c"] for r in rows)
        avg = sum(r["rating"] * r["c"] for r in rows) / total
        lines = ["<b>Оцінки</b>  ·  середня %.1f з %d" % (avg, total), ""]
        for r in rows:
            lines.append("%s — %d" % ("★" * r["rating"], r["c"]))
        if bad:
            lines += ["", "<b>Що писали незадоволені</b>"]
            for b in bad:
                lines.append("#%d · %s · %s\n%s" % (b["id"], b["name"],
                                                    "★" * b["rating"],
                                                    b["rating_text"][:200]))
        send(chat_id, "\n".join(lines))
        return

    if text == "/tablycja" and is_admin:
        # Перевірка зв'язку з Google Таблицею: найчастіша помилка — забуте
        # розгортання або розбіжність ключів, і без перевірки це виявляється
        # аж тоді, коли загубиться перший справжній запис.
        if not sheet_url():
            send(chat_id, "Таблиця не підключена: у config.json порожній "
                          "<code>sheet_webhook</code>.")
            return
        made_d, made_t = stamp_parts(now().isoformat())
        probe = {"secret": CFG.get("sheet_secret", ""), "event": "Перевірка",
                 "id": 0, "created_date": made_d, "created_time": made_t,
                 "status": "перевірка", "service": "Перевірка зв'язку",
                 "master": "", "slot_date": "", "slot_time": "", "name": "—",
                 "phone": "—", "username": "", "price": "", "deposit": 0,
                 "paid": 0, "paid_date": "", "paid_time": "", "due": "",
                 "comment": "Цей рядок можна видалити",
                 "created": "%s о %s" % (made_d, made_t),
                 "when": "", "paid_at": ""}
        try:
            sheet_post(json.dumps(probe, ensure_ascii=False))
        except Exception as e:
            send(chat_id, "<b>Таблиця не відповіла.</b>\n%s\n\n"
                          "Найчастіші причини: не зроблено розгортання, "
                          "або в розгортанні стоїть доступ «Тільки я»." % e)
            return
        waiting = 0
        with db() as conn:
            waiting = conn.execute("SELECT COUNT(*) c FROM outbox").fetchone()["c"]
        send(chat_id, "<b>Таблиця відповіла.</b>\nУ ній має з'явитись рядок "
                      "«Перевірка зв'язку» з номером 0 — видаліть його.\n"
                      "У черзі на вигрузку: %d." % waiting)
        if waiting:
            threading.Thread(target=sheet_flush, daemon=True).start()
        return

    if text == "/zayavky" and is_admin:
        with db() as conn:
            rows = conn.execute(
                "SELECT * FROM bookings WHERE status='new' "
                "ORDER BY slot LIMIT 15").fetchall()
        if not rows:
            send(chat_id, "Записів нема.")
            return
        out = ["<b>Найближчі записи</b>", ""]
        for r in rows:
            line = "#%d · %s\n%s" % (r["id"], pretty_slot(r["slot"]), r["service"])
            if r["master_name"]:
                line += " · " + r["master_name"]
            line += "\n%s · %s" % (r["name"], r["phone"])
            if r["deposit"]:
                line += "\n%s %s" % (money(r["deposit"]),
                                      "оплачено" if r["paid"] else "— не оплачено")
            out += [line, ""]
        send(chat_id, "\n".join(out))
        return

    if text == "/export" and is_admin:
        with db() as conn:
            rows = conn.execute("SELECT * FROM bookings ORDER BY id").fetchall()
        path = os.path.join(HERE, "zayavky.csv")
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write("id;послуга;майстер;ціна;коли;ім'я;телефон;статус;створено\n")
            for r in rows:
                f.write(";".join([str(r["id"]), r["service"] or "",
                                  r["master_name"] or "", r["price"] or "",
                                  r["slot"] or "", r["name"] or "",
                                  r["phone"] or "", r["status"] or "",
                                  r["created"] or ""]) + "\n")
        send(chat_id, "Вивантажено %d записів у zayavky.csv" % len(rows))
        return

    # --- кроки сценарію ---
    if step == "name" and text:
        d["name"] = text[:80]
        set_state(chat_id, "phone", d)
        ask_phone(chat_id)
        return

    if step == "phone":
        phone = contact.get("phone_number") if contact else text
        if not phone or not PHONE_RE.search(phone):
            send(chat_id, "Схоже, це не номер. Напишіть у форматі +380...")
            return
        d["phone"] = phone.strip()[:30]
        confirm(chat_id, d, username)
        return

    if step == "question" and text:
        clear_state(chat_id)
        send(chat_id, "Передали. Відповімо найближчим часом.")
        notify(("<b>Запитання</b>\nвід @%s (id %d)\n\n%s\n\n"
                % (username or "без username", chat_id, text[:1500]))
               + ASK_HINT, client_chat=chat_id)
        return

    screen_menu(chat_id)


# --------------------------------------------------------------------------
# Головний цикл
# --------------------------------------------------------------------------

_chat_locks = {}
_locks_guard = threading.Lock()


def chat_lock(chat_id):
    """Один замок на користувача: його натискання обробляються по черзі,
    а різні користувачі — одночасно."""
    with _locks_guard:
        if chat_id not in _chat_locks:
            _chat_locks[chat_id] = threading.Lock()
        return _chat_locks[chat_id]


def update_chat_id(u):
    for key in ("callback_query", "message"):
        part = u.get(key) or {}
        msg = part.get("message") if key == "callback_query" else part
        if msg and msg.get("chat"):
            return msg["chat"].get("id")
    return 0


def handle_update(u):
    """Одне оновлення в окремому потоці, щоб повільна відправка медіа
    не зупиняла весь бот."""
    try:
        if "pre_checkout_query" in u:
            # Відповісти треба протягом 10 секунд, інакше Telegram
            # сам скасує платіж.
            call("answerPreCheckoutQuery",
                 pre_checkout_query_id=u["pre_checkout_query"]["id"], ok=True)
            return
        with chat_lock(update_chat_id(u)):
            if "callback_query" in u:
                handle_callback(u["callback_query"])
            elif "message" in u:
                handle_message(u["message"])
    except Exception:
        # Клієнт не повинен дивитись у «зависле» вікно: кажемо, що сталось,
        # і повертаємо в меню. У лог — чат і кнопка, щоб не шукати навмання.
        chat_id = update_chat_id(u)
        what = ((u.get("callback_query") or {}).get("data")
                or ((u.get("message") or {}).get("text") or "")[:40] or "?")
        print("ЗБІЙ у чаті %s на «%s»:" % (chat_id, what))
        traceback.print_exc()
        if chat_id:
            try:
                send(chat_id, "Не вдалося виконати цю дію. Спробуйте ще раз "
                              "або почніть з меню — /start",
                     inline([[btn("← Меню", "act:menu")]]))
            except Exception:
                traceback.print_exc()


class TaggedStream:
    """Кожен рядок у лозі з часом і назвою клієнта.

    Боти всіх клієнтів пишуть в один файл. Без цього неможливо сказати,
    чий це збій і коли він стався — старі помилки злипаються з новими.
    Заодно знімає потребу в PYTHONUNBUFFERED: пишемо одразу на диск.
    """

    def __init__(self, stream, tag):
        self._s, self._tag, self._fresh = stream, tag, True

    def write(self, text):
        if not text:
            return 0
        out = []
        for part in text.splitlines(True):
            if self._fresh and part.strip():
                out.append("%s [%s] " % (datetime.now().strftime("%H:%M:%S"),
                                         self._tag))
            out.append(part)
            self._fresh = part.endswith("\n")
        self._s.write("".join(out))
        self._s.flush()
        return len(text)

    def flush(self):
        self._s.flush()

    def isatty(self):
        return False


def drop_backlog():
    """Скинути чергу натискань, що накопичилась, поки бот не працював.

    Telegram зберігає оновлення кілька днів. Після простою бот інакше
    отримає натискання, зроблені багато хвилин тому: відповісти на них
    уже не можна (кнопка протухла), а клієнт отримає екрани, яких зараз
    не просив. Беремо тільки останнє і рахуємо з нього.
    """
    last = call("getUpdates", _timeout=20, offset=-1, timeout=0)
    if not last:
        return None
    skipped = last[-1]["update_id"]
    print("Пропущено старі натискання, рахуємо з %d." % (skipped + 1))
    return skipped + 1


def publish_admin_commands(chat_id):
    """Власнику — свій список команд, видимий лише в його чаті."""
    cmds = [{"command": "start", "description": "Головне меню"}]
    if freeapp_url():
        cmds.append({"command": "vilni", "description": "Вільні години"})
    if miniapp_url():
        cmds.append({"command": "rozklad", "description": "Розклад із записами"})
    if (CFG.get("sheet_webhook") or "").strip():
        cmds.append({"command": "tablycja", "description": "Перевірити Google Таблицю"})
    if fb_cfg():
        cmds.append({"command": "vidhuky", "description": "Відгуки клієнтів"})
    if wb_cfg():
        cmds.append({"command": "splyachi", "description": "Сплячі клієнти"})
    return call("setMyCommands", commands=cmds,
                scope={"type": "chat", "chat_id": chat_id}) is not None


def publish_commands():
    """Списки команд: окремо для клієнтів і окремо для робочої групи.

    У групі клієнтських команд бути не повинно, а «розклад» і керування
    групою мають з'являтись у списку по «/» без підказок від нас.
    """
    private = [{"command": "start", "description": "Головне меню"},
               {"command": "skasuvaty", "description": "Скасувати мій запис"}]
    if freeapp_url():
        private.insert(1, {"command": "vilni",
                           "description": "Вільні години"})
    call("setMyCommands", commands=private)
    group = [{"command": "rozklad", "description": "Розклад закладу"},
             {"command": "grupa", "description": "Підключити цю групу до бота"},
             {"command": "vidkluchyty", "description": "Відключити групу"}]
    call("setMyCommands", commands=group,
         scope={"type": "all_group_chats"})
    call("setMyCommands", commands=group,
         scope={"type": "all_chat_administrators"})


def site_loop():
    """Те, що зробили на сайті й у кабінеті, доходить у Telegram за 1–2 секунди, а не після довгого опитування."""
    while True:
        try:
            announce_tick()
            web_events_tick()
        except Exception:
            traceback.print_exc()
            time.sleep(5)
        time.sleep(1.5)


def main():
    tag = os.path.basename(HERE)
    sys.stdout = TaggedStream(sys.stdout, tag)
    sys.stderr = TaggedStream(sys.stderr, tag)
    global POLL_ERR

    init_db()
    if not CFG["token"]:
        return quiet()
    me = call("getMe")
    while not me:                            # немає мережі або ключ скасували — чекаємо; новий ключ підхопить run_all.py
        tgbot.beat(HERE, POLL_ERR or "net")
        if POLL_ERR == "key":
            chores()
        time.sleep(15)
        me = call("getMe")
    if me.get("username"):
        set_setting("bot_username", me["username"])
        set_setting("bot_name", me.get("first_name") or "")
    tgbot.beat(HERE)
    print("Бот @%s запущений. Майстрів: %d. Ctrl+C щоб зупинити."
          % (me.get("username"), len(masters())))

    threading.Thread(target=warm_photos, daemon=True).start()

    publish_commands()

    threading.Thread(target=site_loop, daemon=True).start()
    threading.Thread(target=face_loop, daemon=True).start()

    offset = drop_backlog()
    while True:
        try:
            POLL_ERR = "net"
            updates = call("getUpdates", _timeout=45, offset=offset, timeout=25,
                           allowed_updates=["message", "callback_query",
                                            "pre_checkout_query",
                                            "my_chat_member"])
            tgbot.beat(HERE, POLL_ERR if updates is None else "")
            chores()
            if updates is None:
                time.sleep(3)
                continue
            for u in updates:
                offset = u["update_id"] + 1
                threading.Thread(target=handle_update, args=(u,),
                                 daemon=True).start()
        except KeyboardInterrupt:
            print("\nЗупинено.")
            return
        except Exception:
            traceback.print_exc()
            time.sleep(5)


def chores():
    """Те, що бот робить за часом. Закладу без бота це теж потрібно: неоплачені записи знімаються, таблиця пишеться."""
    if not killed():
        reminders_tick()
        feedback_tick()
        unpaid_tick()
        miss_tick()
        day_tick()
        sheet_flush()


def quiet():
    """Заклад без бота."""
    set_setting("bot_username", "")
    print("Бота не підключено: працюють лише записи й таблиця.")
    threading.Thread(target=site_loop, daemon=True).start()
    while True:
        try:
            chores()
        except Exception:
            traceback.print_exc()
        time.sleep(20)


def face_loop():
    """Назва й опис бота — зі сторінки закладу. Telegram дозволяє міняти їх рідко, тому лише коли справді змінилось."""
    while True:
        try:
            f = tgbot.face(os.path.dirname(HERE), os.path.basename(HERE), CFG)
            mark = CFG["token"].split(":")[0] + json.dumps(f, ensure_ascii=False)
            if setting("bot_face") != mark and not killed():
                set_setting("bot_face", mark)
                if call("setMyName", name=f["n"]):
                    set_setting("bot_name", f["n"])
                call("setMyShortDescription", short_description=f["s"])
                call("setMyDescription", description=f["d"])
        except Exception:
            traceback.print_exc()
        time.sleep(60)


if __name__ == "__main__":
    main()
