# -*- coding: utf-8 -*-
"""Бот закладу: ключ, стан, заміна. Кабінет пише clients/<заклад>/bot.json, run_all.py сам піднімає бота з новим ключем.

bot.json  {token, id, u, n, at} або {off: 1}. Немає файла — діє ключ із config.json, як і раніше.
bot_beat  «час помилка» — бот пише, що він живий; помилка: key — ключ не діє, busy — бот запущено ще десь, net — немає звʼязку.
bot_move  кого ще треба попередити, що бота змінили або вимкнули; надсилає старий бот, черга переживає перезапуск.
Повного ключа кабінет ніколи не віддає.
"""
import html
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request

import kab
import slots
import staff

API = "https://api.telegram.org"
TOKEN = re.compile(r"^(\d{6,12}):[A-Za-z0-9_-]{30,}$")
JOIN_DAYS = 7                     # скільки діє посилання для працівника в повідомленні про нового бота
_lock = threading.Lock()


def _path(clients, name, fn):
    return os.path.join(clients, name, fn)


def _read(clients, name, fn):
    try:
        with open(_path(clients, name, fn), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write(clients, name, fn, d):
    """Файл із ключем читає лише користувач, під яким працює сервер."""
    p = _path(clients, name, fn)
    if d is None:
        if os.path.exists(p):
            os.remove(p)
        return
    fd = os.open(p + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    os.replace(p + ".tmp", p)


def bot_id(token):
    m = TOKEN.match(token or "")
    return m.group(1) if m else ""


def token(clients, name, cfg=None):
    """Чинний ключ бота закладу або порожньо."""
    if os.path.exists(_path(clients, name, "bot.json")):
        return _read(clients, name, "bot.json").get("token") or ""
    t = (cfg if cfg is not None else _read(clients, name, "config.json")).get("token") or ""
    return "" if t.startswith("ВСТАВТЕ") else t


def ask(tok, method, **params):
    """→ (відповідь, код, опис помилки). Код 0 — немає звʼязку."""
    try:
        req = urllib.request.Request("%s/bot%s/%s" % (API, tok, method), data=json.dumps(params).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=12) as r:
            d = json.loads(r.read().decode("utf-8"))
        return d.get("result"), 200, ""
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read().decode("utf-8"))
        except ValueError:
            d = {}
        if e.code == 429:
            return None, 429, str((d.get("parameters") or {}).get("retry_after") or 5)
        return None, e.code, d.get("description") or ""
    except Exception:
        return None, 0, ""


# ─── стан ───
def beat(folder, err=""):
    """Бот: я живий."""
    p = os.path.join(folder, "bot_beat")
    try:
        with open(p + ".tmp", "w") as f:
            f.write("%d %s" % (time.time(), err))
        os.replace(p + ".tmp", p)
    except OSError:
        pass


WHY = {"key": "Ключ більше не діє: його змінили або бота видалили. Вставте новий ключ із @BotFather.",
       "busy": "Цей бот одночасно працює в іншому сервісі. Відключіть його там або створіть для закладу окремого бота.",
       "net": "Немає звʼязку з Telegram. Пробуємо ще раз самі."}


def may(cfg, me):
    return me["role"] == "owner" or (me["role"] == "admin" and bool(slots.biz_rules(cfg)["adm"]["int"]))


def _chats(conn, future=""):
    """Клієнти, які колись писали боту; future — лише ті, хто має запис попереду."""
    if future:
        got = conn.execute("SELECT DISTINCT chat_id FROM bookings WHERE chat_id>0 AND status='new' AND slot>=?", (future,))
    else:
        got = conn.execute("SELECT chat_id FROM bookings WHERE chat_id>0 UNION SELECT chat_id FROM clients WHERE chat_id>0")
    return [r[0] for r in got]


def state(clients, name, cfg, me, now):
    if not may(cfg, me):
        return None
    tok, b, own = token(clients, name, cfg), _read(clients, name, "bot.json"), me["role"] == "owner"
    conn = kab.rw(clients, name)
    try:
        u = b.get("u") or (_kv(conn, "bot_username") if tok else "")
        out = {"u": u, "n": b.get("n") or _kv(conn, "bot_name") or cfg.get("business") or "", "st": "", "why": "", "own": 1 if own else 0,
               "cnt": len(_chats(conn)), "fut": len(_chats(conn, now.isoformat(timespec="minutes"))), "grp": 1 if _kv(conn, "group_id") not in ("", "0") else 0}
    finally:
        conn.close()
    if not tok:
        out["u"] = ""
    else:
        try:
            with open(_path(clients, name, "bot_beat")) as f:
                at, err = (f.read() + " ").split(" ", 1)
            at, err = int(at), err.strip()
        except (OSError, ValueError):
            at, err = 0, ""
        since = b.get("at") or 0
        if at <= since or not at:
            out["st"] = "wait" if since and time.time() - since < 60 else "bad"
        else:
            out["st"] = "bad" if err or time.time() - at > 120 else "ok"
        if out["st"] == "bad":
            out["why"] = WHY.get(err if at > since else "", "Бот зараз не відповідає. Зазвичай він піднімається сам за хвилину.")
    mv = _read(clients, name, "bot_move")
    if mv.get("left"):
        out["mv"] = {"left": len(mv["left"]), "all": mv["all"]}
    elif mv.get("end") and time.time() - mv["end"] < 86400:
        out["mv"] = {"left": 0, "all": mv["all"], "ok": mv["ok"]}
    return out


def _kv(conn, k):
    r = conn.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
    return (r[0] or "") if r else ""


# ─── дії кабінету ───
def _check(clients, name, tok):
    tok = str(tok or "").strip()
    if not TOKEN.match(tok):
        raise staff.No("Це не схоже на ключ. Скопіюйте його з @BotFather повністю, разом із цифрами до двокрапки.")
    me, code, _ = ask(tok, "getMe")
    if not me:
        raise staff.No("Telegram не прийняв цей ключ. Скопіюйте його з @BotFather ще раз." if code in (401, 404) else
                       "Немає звʼязку з Telegram. Спробуйте ще раз за хвилину.")
    for other in sorted(os.listdir(clients)):
        if other != name and os.path.isfile(_path(clients, other, "config.json")) and bot_id(token(clients, other)) == bot_id(tok):
            raise staff.No("Цей бот уже працює в іншому закладі. Створіть для цього закладу окремого бота.")
    return tok, me


def act(clients, name, cfg, me, d, now, site, biz):
    """check — перевірити ключ, link — підключити, off — відключити. → доповнення до стану."""
    if not may(cfg, me):
        raise staff.No("Бота підключає власник. Доступ адміністраторам дають у «Налаштуваннях».")
    do, was = str(d.get("do") or "state"), token(clients, name, cfg)
    if do == "state":
        return {}
    if do in ("check", "link"):
        tok, bot = _check(clients, name, d.get("token"))
        other = bool(was) and bot_id(was) != bot_id(tok)
        if other and me["role"] != "owner":
            raise staff.No("Замінити бота на іншого може лише власник.")
        if do == "check":
            hook = (ask(tok, "getWebhookInfo")[0] or {}).get("url")
            return {"found": {"u": bot.get("username") or "", "n": bot.get("first_name") or "", "other": 1 if other else 0,
                              "same": 1 if was and not other else 0, "hook": 1 if hook else 0}}
        ask(tok, "deleteWebhook")
        with _lock:
            conn = kab.rw(clients, name)
            try:
                if other:
                    _move(clients, name, cfg, conn, was, bot.get("username") or "", biz, now)
                    for t in ("photos", "threads", "pay_msgs", "state"):     # номери фото й повідомлень чинні лише для старого бота
                        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone():
                            conn.execute("DELETE FROM " + t)
                _put(conn, "bot_username", bot.get("username") or "")
                _put(conn, "bot_name", bot.get("first_name") or "")
                conn.commit()
            finally:
                conn.close()
            _write(clients, name, "bot.json", {"token": tok, "id": bot_id(tok), "u": bot.get("username") or "", "n": bot.get("first_name") or "", "at": int(time.time())})
        return {"msg": "Бота підключено. За кілька секунд він запрацює."}
    if do == "off":
        if me["role"] != "owner":
            raise staff.No("Відключити бота може лише власник.")
        if not was:
            return {}
        with _lock:
            conn = kab.rw(clients, name)
            try:
                left = [{"c": c, "t": "off"} for c in _chats(conn, now.isoformat(timespec="minutes"))]
                _put(conn, "bot_username", "")
                conn.commit()
            finally:
                conn.close()
            _queue(clients, name, was, left, "", biz, site)
            _write(clients, name, "bot.json", {"off": 1, "at": int(time.time())})
        return {"msg": "Бота відключено. Запис на сайті працює далі."}
    raise staff.No("Невідома дія.")


def _put(conn, k, v):
    conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)", (k, v))


def _move(clients, name, cfg, conn, old, new, biz, now):
    """Працівникам — нове особисте посилання, клієнтам — кнопка на нового бота, робочій групі — прохання додати його."""
    left, seen = [], set()
    for r in conn.execute("SELECT id, tg_chat FROM staff WHERE gone=0 AND tg_chat>0").fetchall():
        code = secrets.token_urlsafe(15)
        conn.execute("UPDATE staff SET tg_chat=0, tg_name='', tg_code=? WHERE id=?",
                     ("%s|%d" % (staff._h(code), time.time() + JOIN_DAYS * 86400 - staff.TG_TTL), r["id"]))
        left.append({"c": r["tg_chat"], "t": "staff", "k": "s-" + code})
        seen.add(r["tg_chat"])
    for a in cfg.get("admin_ids") or []:
        if a not in seen:
            left.append({"c": a, "t": "admin"})
            seen.add(a)
    g = _kv(conn, "group_id")
    if g and g != "0":
        left.append({"c": int(g), "t": "group"})
    left += [{"c": c, "t": "client"} for c in _chats(conn) if c not in seen]
    _queue(clients, name, old, left, new, biz, "")


def _queue(clients, name, old, left, new, biz, site):
    _write(clients, name, "bot_move", {"token": old, "u": new, "biz": biz, "site": site, "left": left, "all": len(left), "ok": 0} if left else None)


def letter(mv, x):
    """→ (текст, кнопка) для одного адресата."""
    biz, new, link = html.escape(mv["biz"]), mv["u"], "https://t.me/" + mv["u"]
    if x["t"] == "off":
        return ("<b>%s</b>\nБот більше не працює, тож нагадування сюди не прийдуть. Ваш запис лишається в силі." % biz,
                ("Сторінка закладу", mv["site"]) if mv["site"].startswith("https://") else None)
    if x["t"] == "client":
        return ("<b>%s: у нас новий бот</b>\nТепер запис і нагадування тут: @%s\n\nВідкрийте його й натисніть «Почати», щоб нагадування"
                " приходили й далі. Ваші записи збережені." % (biz, new), ("Відкрити нового бота", link))
    if x["t"] == "group":
        return ("<b>Бота закладу змінено</b>\nДодайте в цю групу @%s — тоді нові записи й скасування приходитимуть сюди, як раніше." % new,
                ("Відкрити нового бота", link))
    return ("<b>%s: бота закладу змінено</b>\nНатисніть кнопку, а потім «Почати», щоб і далі отримувати сповіщення про записи." % biz,
            ("Відкрити нового бота", link + ("?start=" + x["k"] if x.get("k") else "")))


def move_tick(clients, name, limit=20):
    """Надіслати наступну частину повідомлень. → скільки лишилось."""
    with _lock:
        mv = _read(clients, name, "bot_move")
        left = mv.get("left") or []
        for x in left[:limit]:
            text, b = letter(mv, x)
            p = {"chat_id": x["c"], "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
            if b:
                p["reply_markup"] = {"inline_keyboard": [[{"text": b[0], "url": b[1]}]]}
            res, code, why = ask(mv["token"], "sendMessage", **p)
            if code == 429:
                time.sleep(min(30, int(why)))
                break
            if code == 0:
                break                                    # немає звʼязку — продовжимо за хвилину
            if code == 401:                              # старий ключ уже скасували: написати нікому не можна
                mv["left"] = left = []
                break
            mv["ok"] += 1 if res else 0
            left = left[1:]
            mv["left"] = left
            _write(clients, name, "bot_move", mv)
            time.sleep(0.05)
        if not left and mv.get("token"):
            _write(clients, name, "bot_move", {"all": mv["all"], "ok": mv["ok"], "end": int(time.time())})   # старий ключ далі не зберігаємо
        return len(left)


def loop(clients):
    """У сервері сайту: розсилка про зміну бота."""
    while True:
        n = 0
        try:
            for name in sorted(os.listdir(clients)):
                p = _path(clients, name, "bot_move")
                if os.path.exists(p) and _read(clients, name, "bot_move").get("left"):
                    n += move_tick(clients, name)
        except Exception as e:
            print("tgbot:", e, flush=True)
        time.sleep(1 if n else 4)


def wipe(clients, name):
    """Заклад стерто назавжди: ключа теж немає."""
    _write(clients, name, "bot.json", {"off": 1})
    _write(clients, name, "bot_move", None)


# ─── назва й опис бота — зі сторінки закладу ───
def face(clients, name, cfg):
    pub = kab.page_public(clients, name) or {}
    biz = (pub.get("name") or cfg.get("business") or name).strip()
    sub = ", ".join(x for x in ((pub.get("sub") or "").strip(), (pub.get("city") or "").strip()) if x)
    head = biz + (" — " + sub if sub else "")
    return {"n": biz[:64], "s": (head + ". Онлайн-запис і нагадування.")[:120],
            "d": (head + ".\n\nТут можна записатися, перенести чи скасувати візит і отримати нагадування. Натисніть «Почати».")[:512]}
