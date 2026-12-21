"""Кабінет працівників на сайті: вхід через бота, записи, додати, перенести, скасувати.

Вхід: працівник пише боту /kabinet, бот кладе в базу закладу одноразовий
ключ (web_login) і дає посилання …/<заклад>/kabinet/?t=<ключ>. Сторінка
міняє ключ на сесію в cookie (web_sess) — 30 днів на цьому пристрої.

Сповістити групу й клієнта може лише бот, тож зміни зі сторінки
кладуться в web_events, а бот забирає їх у своєму циклі.
"""
import json
import os
import re
import secrets
import sqlite3
import time
import uuid

import slots

LOGIN_TTL = 10 * 60               # посилання з бота живе 10 хвилин
SESS_TTL = 30 * 24 * 3600         # вхід на пристрої — 30 днів
PAGE_FILE = "kabinet.html"


def db_path(clients, name):
    return os.path.join(clients, name, "zayavky.db")


def ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS web_login(
        token TEXT PRIMARY KEY, uid INTEGER, created REAL, used INTEGER DEFAULT 0)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS web_sess(
        sid TEXT PRIMARY KEY, uid INTEGER, created REAL)""")
    conn.execute(CLIENTS_SQL)
    conn.execute("""CREATE TABLE IF NOT EXISTS web_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT, booking_id INTEGER, kind TEXT,
        old_slot TEXT, by TEXT, created TEXT, done INTEGER DEFAULT 0)""")


# ─── база клієнтів: одна картка на номер телефону ─────────────────────
CLIENTS_SQL = """CREATE TABLE IF NOT EXISTS clients(
    id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT UNIQUE, name TEXT,
    username TEXT, chat_id INTEGER, ig TEXT, sex TEXT, source TEXT,
    first_seen TEXT, note TEXT, note_by TEXT, note_at TEXT)"""


def pkey(phone):
    """Ключ клієнта — останні 9 цифр номера (067…, +38067…, 38067… — одна людина)."""
    d = re.sub(r"\D", "", str(phone or ""))
    return d[-9:] if len(d) >= 9 else ""


def client_touch(conn, name, phone, username="", chat_id=0, source="", when=""):
    """Новий клієнт — створюємо; відомий — дописуємо порожні поля.

    Повертає імʼя з бази: воно одне скрізь (бот, сайт, кабінет).
    """
    conn.execute(CLIENTS_SQL)
    k = pkey(phone)
    name = str(name or "").strip()
    if not k:
        return name
    username = str(username or "").strip().lstrip("@")
    chat_id = int(chat_id or 0)
    if chat_id:
        # той самий Telegram уже привʼязаний до іншого номера — це запис «за іншу людину»
        other = conn.execute("SELECT 1 FROM clients WHERE chat_id=? AND phone!=?",
                             (chat_id, k)).fetchone()
        if other:
            chat_id, username = 0, ""
    r = conn.execute("SELECT * FROM clients WHERE phone=?", (k,)).fetchone()
    if r:
        conn.execute("UPDATE clients SET"
                     " name = CASE WHEN COALESCE(name,'')='' THEN ? ELSE name END,"
                     " username = CASE WHEN COALESCE(username,'')='' THEN ? ELSE username END,"
                     " chat_id = CASE WHEN COALESCE(chat_id,0)=0 THEN ? ELSE chat_id END"
                     " WHERE phone=?", (name, username, chat_id, k))
        return r[2] or name
    conn.execute("INSERT INTO clients(phone, name, username, chat_id, source, first_seen)"
                 " VALUES(?,?,?,?,?,?)",
                 (k, name, username, chat_id, source,
                  when or time.strftime("%Y-%m-%dT%H:%M:%S")))
    return name


def client_name(conn, phone):
    conn.execute(CLIENTS_SQL)
    r = conn.execute("SELECT name FROM clients WHERE phone=?", (pkey(phone),)).fetchone()
    return r[0] if r and r[0] else ""


def source_of(r):
    src = (r["source"] if "source" in r.keys() else "") or ""
    if src == "сайт":
        return "site"
    if not src and (r["chat_id"] or 0) > 0:
        return "bot"
    return "manual"


def sync_clients(conn):
    """Старі записи → картки клієнтів (лише тих, кого ще немає)."""
    conn.execute(CLIENTS_SQL)
    for r in conn.execute("SELECT * FROM bookings WHERE status!='cancelled' ORDER BY id").fetchall():
        client_touch(conn, r["name"], r["phone"], r["username"] if "username" in r.keys() else "",
                     r["chat_id"] or 0, source_of(r), r["created"] or r["slot"] or "")


def rw(clients, name):
    conn = sqlite3.connect(db_path(clients, name), timeout=15)
    conn.row_factory = sqlite3.Row
    ensure(conn)
    return conn


def new_login(clients, name, uid):
    """Для бота: одноразовий ключ входу."""
    tok = secrets.token_urlsafe(24)
    conn = rw(clients, name)
    try:
        conn.execute("DELETE FROM web_login WHERE created < ?", (time.time() - 86400,))
        conn.execute("INSERT INTO web_login(token, uid, created) VALUES(?,?,?)",
                     (tok, int(uid), time.time()))
        conn.commit()
    finally:
        conn.close()
    return tok


def use_login(clients, name, tok):
    """Ключ → нова сесія. None, якщо ключ чужий, старий або вже використаний."""
    if not tok or not re.match(r"^[A-Za-z0-9_-]{20,64}$", tok):
        return None
    conn = rw(clients, name)
    try:
        r = conn.execute("SELECT uid, created, used FROM web_login WHERE token=?",
                         (tok,)).fetchone()
        if not r or r["used"] or time.time() - r["created"] > LOGIN_TTL:
            return None
        cur = conn.execute("UPDATE web_login SET used=1 WHERE token=? AND used=0", (tok,))
        if cur.rowcount != 1:
            return None
        sid = secrets.token_urlsafe(32)
        conn.execute("INSERT INTO web_sess(sid, uid, created) VALUES(?,?,?)",
                     (sid, r["uid"], time.time()))
        conn.commit()
        return sid
    finally:
        conn.close()


def sess_uid(clients, name, sid):
    if not sid or not re.match(r"^[A-Za-z0-9_-]{20,64}$", sid):
        return 0
    if not os.path.isfile(db_path(clients, name)):
        return 0
    conn = rw(clients, name)
    try:
        r = conn.execute("SELECT uid, created FROM web_sess WHERE sid=?", (sid,)).fetchone()
        if not r or time.time() - r["created"] > SESS_TTL:
            return 0
        return int(r["uid"] or 0)
    finally:
        conn.close()


def drop_sess(clients, name, sid):
    conn = rw(clients, name)
    try:
        conn.execute("DELETE FROM web_sess WHERE sid=?", (sid or "",))
        conn.commit()
    finally:
        conn.close()


def cookie_name(name):
    return "zk_" + re.sub(r"[^a-z0-9]", "", name.lower())


def read_cookie(header, name):
    want = cookie_name(name)
    for part in (header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == want:
            return v
    return ""


def rows(clients, name, a, b):
    """Записи між датами a і b (включно), усі стани."""
    path = db_path(clients, name)
    if not os.path.isfile(path):
        return []
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        have = {r[1] for r in conn.execute("PRAGMA table_info(bookings)")}
        cols = [c for c in ("id", "slot", "name", "phone", "service", "master_id",
                            "master_name", "price", "minutes", "deposit", "paid",
                            "status", "username", "comment", "source", "chat_id")
                if c in have]
        cur = conn.execute("SELECT %s FROM bookings WHERE slot >= ? AND slot < ?"
                           " ORDER BY slot" % ",".join(cols),
                           (a + "T00:00", b + "T99"))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def booking(clients, name, bid):
    conn = rw(clients, name)
    try:
        r = conn.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
        return dict(r) if r else None
    finally:
        conn.close()


def busy(cfg, W, name, day, skip=None):
    """Зайняті клітинки дня по майстрах; skip — запис, який переносимо."""
    import math
    from datetime import datetime, timedelta
    step = slots.step_minutes(cfg)
    out = {}
    for r in W.rows_for(name, day + "T00:00", day + "T23:59"):
        if r["status"] == "cancelled" or (skip and r["id"] == skip):
            continue
        try:
            start = datetime.fromisoformat(r["slot"])
        except (TypeError, ValueError):
            continue
        n = max(1, math.ceil((r["minutes"] or step) / step))
        box = out.setdefault(r["master_id"] or "", set())
        for i in range(n):
            box.add((start + timedelta(minutes=step * i)).isoformat(timespec="minutes"))
    return out


def check_time(cfg, W, name, day, hhmm, sid, mid, skip=None):
    """Вільна година під послугу й майстра. Повертає iso-слот або None."""
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(day or "")) or \
            not re.match(r"^\d{2}:\d{2}$", str(hhmm or "")):
        return None
    m = slots.master_by_id(cfg, mid) if mid else None
    b = busy(cfg, W, name, day, skip)
    free = slots.free_times(cfg, day, m, sid, b.get(mid or "", set()),
                            W.now_of(cfg), W.tz_of(cfg))
    want = [iso for iso, label in free if label == hhmm]
    return want[0] if want else None


def info(cfg, W, name, uid):
    svc = []
    for sv in cfg.get("services") or []:
        svc.append({"id": sv.get("id"), "name": sv.get("name"),
                    "price": str(sv.get("price", "")),
                    "minutes": int(sv.get("duration") or slots.step_minutes(cfg))})
    ms = []
    for m in cfg.get("masters") or []:
        ms.append({"id": m.get("id"), "name": m.get("name"),
                   "short": (m.get("name") or "").split(" ")[0],
                   "role": m.get("role", ""),
                   "services": {k: str(v) for k, v in (m.get("services") or {}).items()},
                   "workdays": m.get("workdays"), "from": m.get("work_start"),
                   "to": m.get("work_end")})
    n = W.now_of(cfg)
    return {"business": cfg.get("business", ""), "niche": cfg.get("niche", ""),
            "uid": uid, "owner": uid in (cfg.get("admin_ids") or []),
            "services": svc, "masters": ms, "today": n.date().isoformat(),
            "step": slots.step_minutes(cfg),
            "workdays": cfg.get("workdays") or [0, 1, 2, 3, 4, 5, 6],
            "from": cfg.get("work_start", "10:00"), "to": cfg.get("work_end", "20:00"),
            "bot": W.setting_of(name, "bot_username"),
            "site": "/%s/site/" % name}


def event(conn, bid, kind, old, by):
    conn.execute("INSERT INTO web_events(booking_id, kind, old_slot, by, created)"
                 " VALUES(?,?,?,?,?)",
                 (bid, kind, old or "", by or "", time.strftime("%Y-%m-%dT%H:%M:%S")))


def do_add(cfg, W, name, body, by):
    who = str(body.get("name") or "").strip()[:80]
    phone = str(body.get("phone") or "").strip()[:30]
    if not who:
        return 400, {"error": "Вкажіть імʼя клієнта."}
    if len(re.sub(r"[^\d]", "", phone)) < 9:
        return 400, {"error": "Вкажіть телефон."}
    sid = str(body.get("service") or "").strip()
    sv = slots.service_by_id(cfg, sid)
    if not sv:
        return 400, {"error": "Оберіть послугу."}
    mid = str(body.get("master") or "").strip()
    m = slots.master_by_id(cfg, mid) if mid else None
    if (cfg.get("masters") or []) and m is None:
        return 400, {"error": "Оберіть майстра."}
    if m is not None and sid not in (m.get("services") or {}):
        return 400, {"error": "Цей майстер не робить цю послугу."}
    slot = check_time(cfg, W, name, body.get("day"), body.get("time"), sid, mid)
    if not slot:
        return 409, {"error": "Цю годину вже зайняли або вона не підходить під цю послугу."}
    try:
        dep = max(0, int(body.get("deposit") or 0))
    except (TypeError, ValueError):
        dep = 0
    full = W.money_digits(W.price_for(cfg, sid, mid)) if hasattr(W, "money_digits") else 0
    if full and dep > full:
        return 400, {"error": "Передоплата більша за вартість."}
    paid = 1 if (dep and body.get("paid")) else 0
    conn = rw(W.CLIENTS, name)
    try:
        who = client_touch(conn, who, phone, source="manual") or who
        conn.commit()
    finally:
        conn.close()
    claim = uuid.uuid4().hex[:16]
    bid = W.add_booking(name, {
        "chat_id": 0, "username": "", "service": sv.get("name", ""),
        "slot": slot, "name": who, "phone": phone,
        "comment": str(body.get("comment") or "").strip()[:500],
        "status": "new", "created": W.now_of(cfg).isoformat(timespec="seconds"),
        "master_id": mid, "master_name": (m or {}).get("name", ""),
        "price": W.price_for(cfg, sid, mid),
        "minutes": int(sv.get("duration") or slots.step_minutes(cfg)),
        "paid": paid, "deposit": dep, "discount": 0,
        "source": by, "announced": 0, "claim": claim})
    me = W.setting_of(name, "bot_username")
    return 200, {"ok": True, "id": bid, "slot": slot,
                 "link": ("https://t.me/%s?start=p-%s" % (me, claim)) if me else ""}


def do_cancel(cfg, W, name, body, by):
    try:
        bid = int(body.get("id"))
    except (TypeError, ValueError):
        return 400, {"error": "Немає такого запису."}
    conn = rw(W.CLIENTS, name)
    try:
        r = conn.execute("SELECT slot, status FROM bookings WHERE id=?", (bid,)).fetchone()
        if not r:
            return 404, {"error": "Немає такого запису."}
        if r["status"] != "new":
            return 409, {"error": "Цей запис уже не активний."}
        conn.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (bid,))
        event(conn, bid, "cancel", r["slot"], by)
        conn.commit()
    finally:
        conn.close()
    return 200, {"ok": True}


def do_move(cfg, W, name, body, by):
    try:
        bid = int(body.get("id"))
    except (TypeError, ValueError):
        return 400, {"error": "Немає такого запису."}
    b = booking(W.CLIENTS, name, bid)
    if not b:
        return 404, {"error": "Немає такого запису."}
    if b.get("status") != "new":
        return 409, {"error": "Цей запис уже не активний."}
    mid = str(body.get("master") or b.get("master_id") or "").strip()
    m = slots.master_by_id(cfg, mid) if mid else None
    sv = next((s for s in cfg.get("services") or [] if s.get("name") == b.get("service")), None)
    sid = (sv or {}).get("id", "")
    if not sv:
        return 400, {"error": "Послуги цього запису вже немає в налаштуваннях."}
    if m is not None and sid not in (m.get("services") or {}):
        return 400, {"error": "Цей майстер не робить цю послугу."}
    slot = check_time(cfg, W, name, body.get("day"), body.get("time"), sid, mid, skip=bid)
    if slot:
        conn = rw(W.CLIENTS, name)
        try:
            conn.execute("UPDATE bookings SET slot=?, master_id=?, master_name=?, price=?"
                         " WHERE id=? AND status='new'",
                         (slot, mid, (m or {}).get("name", ""),
                          W.price_for(cfg, sid, mid) or b.get("price"), bid))
            try:
                conn.execute("DELETE FROM reminders WHERE booking_id=?", (bid,))
            except sqlite3.OperationalError:
                pass
            event(conn, bid, "move", b.get("slot"), by)
            conn.commit()
        finally:
            conn.close()
    if not slot:
        return 409, {"error": "Цю годину вже зайняли або вона не підходить під цю послугу."}
    try:
        dep = max(0, int(body.get("deposit") or 0))
    except (TypeError, ValueError):
        dep = 0
    full = W.money_digits(W.price_for(cfg, sid, mid)) if hasattr(W, "money_digits") else 0
    if full and dep > full:
        return 400, {"error": "Передоплата більша за вартість."}
    paid = 1 if (dep and body.get("paid")) else 0
    conn = rw(W.CLIENTS, name)
    try:
        who = client_touch(conn, who, phone, source="manual") or who
        conn.commit()
    finally:
        conn.close()
    claim = uuid.uuid4().hex[:16]
    bid = W.add_booking(name, {
        "chat_id": 0, "username": "", "service": sv.get("name", ""),
        "slot": slot, "name": who, "phone": phone,
        "comment": str(body.get("comment") or "").strip()[:500],
        "status": "new", "created": W.now_of(cfg).isoformat(timespec="seconds"),
        "master_id": mid, "master_name": (m or {}).get("name", ""),
        "price": W.price_for(cfg, sid, mid),
        "minutes": int(sv.get("duration") or slots.step_minutes(cfg)),
        "paid": paid, "deposit": dep, "discount": 0,
        "source": by, "announced": 0, "claim": claim})
    me = W.setting_of(name, "bot_username")
    return 200, {"ok": True, "id": bid, "slot": slot,
                 "link": ("https://t.me/%s?start=p-%s" % (me, claim)) if me else ""}


def do_cancel(cfg, W, name, body, by):
    try:
        bid = int(body.get("id"))
    except (TypeError, ValueError):
        return 400, {"error": "Немає такого запису."}
    conn = rw(W.CLIENTS, name)
    try:
        r = conn.execute("SELECT slot, status FROM bookings WHERE id=?", (bid,)).fetchone()
        if not r:
            return 404, {"error": "Немає такого запису."}
        if r["status"] != "new":
            return 409, {"error": "Цей запис уже не активний."}
        conn.execute("UPDATE bookings SET status='cancelled' WHERE id=?", (bid,))
        event(conn, bid, "cancel", r["slot"], by)
        conn.commit()
    finally:
        conn.close()
    return 200, {"ok": True}


def do_move(cfg, W, name, body, by):
    try:
        bid = int(body.get("id"))
    except (TypeError, ValueError):
        return 400, {"error": "Немає такого запису."}
    b = booking(W.CLIENTS, name, bid)
    if not b:
        return 404, {"error": "Немає такого запису."}
    if b.get("status") != "new":
        return 409, {"error": "Цей запис уже не активний."}
    mid = str(body.get("master") or b.get("master_id") or "").strip()
    m = slots.master_by_id(cfg, mid) if mid else None
    sv = next((s for s in cfg.get("services") or [] if s.get("name") == b.get("service")), None)
    sid = (sv or {}).get("id", "")
    if not sv:
        return 400, {"error": "Послуги цього запису вже немає в налаштуваннях."}
    if m is not None and sid not in (m.get("services") or {}):
        return 400, {"error": "Цей майстер не робить цю послугу."}
    slot = check_time(cfg, W, name, body.get("day"), body.get("time"), sid, mid, skip=bid)
    if slot:
        conn = rw(W.CLIENTS, name)
        try:
            conn.execute("UPDATE bookings SET slot=?, master_id=?, master_name=?, price=?"
                         " WHERE id=? AND status='new'",
                         (slot, mid, (m or {}).get("name", ""),
                          W.price_for(cfg, sid, mid) or b.get("price"), bid))
            try:
                conn.execute("DELETE FROM reminders WHERE booking_id=?", (bid,))
            except sqlite3.OperationalError:
                pass
            event(conn, bid, "move", b.get("slot"), by)
            conn.commit()
        finally:
            conn.close()
    if not slot:
        return 409, {"error": "Ця година зайнята або не підходить під послугу."}
    return 200, {"ok": True, "slot": slot}


def free(cfg, W, name, day, sid, mid, skip=None):
    """Вільні години дня для форми: по майстрах, що роблять послугу."""
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(day or "")):
        return []
    b = busy(cfg, W, name, day, skip)
    n, z = W.now_of(cfg), W.tz_of(cfg)
    ms = cfg.get("masters") or []
    if not ms:
        return [{"id": "", "name": cfg.get("business", ""),
                 "times": [t[1] for t in slots.free_times(cfg, day, None, sid, b.get("", set()), n, z)]}]
    out = []
    for m in ms:
        if mid and m.get("id") != mid:
            continue
        if sid and sid not in (m.get("services") or {}):
            continue
        t = slots.free_times(cfg, day, m, sid, b.get(m.get("id") or "", set()), n, z)
        out.append({"id": m.get("id"), "name": m.get("name"), "times": [x[1] for x in t]})
    return out


def clients_list(clients, name):
    conn = rw(clients, name)
    try:
        sync_clients(conn)
        conn.commit()
        return [dict(r) for r in conn.execute("SELECT * FROM clients ORDER BY id")]
    finally:
        conn.close()


def do_note(cfg, W, name, body, by):
    k = pkey(body.get("phone"))
    note = str(body.get("note") or "").strip()[:400]
    conn = rw(W.CLIENTS, name)
    try:
        cur = conn.execute("UPDATE clients SET note=?, note_by=?, note_at=? WHERE phone=?",
                           (note, by, time.strftime("%Y-%m-%dT%H:%M:%S"), k))
        conn.commit()
        if cur.rowcount != 1:
            return 404, {"error": "Немає такого клієнта."}
    finally:
        conn.close()
    return 200, {"ok": True}


def do_client(cfg, W, name, body, by):
    """«Новий клієнт» з кабінету: картка без запису."""
    who = str(body.get("name") or "").strip()[:80]
    k = pkey(body.get("phone"))
    if len(who) < 2:
        return 400, {"error": "Впишіть імʼя."}
    if not k:
        return 400, {"error": "Впишіть справжній номер телефону."}
    conn = rw(W.CLIENTS, name)
    try:
        r = conn.execute("SELECT name FROM clients WHERE phone=?", (k,)).fetchone()
        if r:
            return 409, {"error": "Цей номер уже в базі: %s." % (r[0] or "без імені")}
        conn.execute("INSERT INTO clients(phone, name, username, ig, sex, source, first_seen,"
                     " note, note_by, note_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (k, who, str(body.get("tg") or "").strip().lstrip("@")[:40],
                      str(body.get("ig") or "").strip().lstrip("@")[:40],
                      "ж" if body.get("sex") == "ж" else "ч", "manual",
                      time.strftime("%Y-%m-%dT%H:%M:%S"),
                      str(body.get("note") or "").strip()[:400], by,
                      time.strftime("%Y-%m-%dT%H:%M:%S")))
        conn.commit()
    finally:
        conn.close()
    return 200, {"ok": True}
