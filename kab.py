"""Кабінет працівників на сайті: записи, додати, перенести, скасувати.

Вхід за поштою — у staff.py. Запасний вхід власника: він пише боту /kabinet,
бот кладе в базу закладу одноразовий ключ (web_login) і дає посилання
…/<заклад>/kabinet/?t=<ключ>. Сторінка міняє ключ на сесію в cookie (web_sess) —
30 днів на цьому пристрої. staff — хто саме зайшов (id працівника).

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
import zlib
from datetime import date, datetime, timedelta

import slots

LOGIN_TTL = 10 * 60               # посилання з бота живе 10 хвилин
SESS_TTL = 30 * 24 * 3600         # вхід на пристрої — 30 днів
PAGE_FILE = "kabinet.html"


def db_path(clients, name):
    return os.path.join(clients, name, "zayavky.db")


# discount, price_full — знижка, % і ціна до неї; pay_said — клієнт натиснув «Я оплатив»; pay_till — до коли чекаємо;
# pay_key — ключ сторінки клієнта; refund: 1 — повернути, 2 — вирішує заклад, 3 — повернули, 4 — не повертаємо
PAY_COLS = (("discount", "INTEGER DEFAULT 0"), ("price_full", "TEXT"), ("pay_said", "TEXT"), ("pay_till", "TEXT"),
            ("pay_key", "TEXT"), ("refund", "INTEGER DEFAULT 0"), ("paid_at", "TEXT"), ("pay_mode", "TEXT"),
            ("miss", "INTEGER DEFAULT 0"), ("asked_at", "TEXT"), ("rating", "INTEGER"), ("rating_text", "TEXT"),
            ("rated_at", "TEXT"), ("text_hide", "INTEGER DEFAULT 0"),
            ("sure", "INTEGER DEFAULT 0"), ("claim", "TEXT"),
            ("rec", "TEXT"), ("rec_ask", "TEXT"),      # квитанція клієнта; rec_ask — коли попросили її надіслати
            ("source", "TEXT"))                        # звідки запис: сайт, імʼя працівника або порожньо — бот


def ensure(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS web_login(
        token TEXT PRIMARY KEY, uid INTEGER, created REAL, used INTEGER DEFAULT 0)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS web_sess(
        sid TEXT PRIMARY KEY, uid INTEGER, created REAL)""")
    for tb in ("web_login", "web_sess"):
        if "staff" not in {r[1] for r in conn.execute("PRAGMA table_info(%s)" % tb)}:
            conn.execute("ALTER TABLE %s ADD COLUMN staff TEXT" % tb)
    if "as_role" not in {r[1] for r in conn.execute("PRAGMA table_info(web_sess)")}:
        conn.execute("ALTER TABLE web_sess ADD COLUMN as_role TEXT")
    conn.execute("""CREATE TABLE IF NOT EXISTS staff(
        id TEXT PRIMARY KEY, name TEXT, email TEXT DEFAULT '', phone TEXT DEFAULT '', sex TEXT DEFAULT 'ч',
        role TEXT, created REAL, inv_at REAL DEFAULT 0, seen_at REAL DEFAULT 0, gone REAL DEFAULT 0)""")
    have = {r[1] for r in conn.execute("PRAGMA table_info(staff)")}
    for c, decl in (("tg_chat", "INTEGER DEFAULT 0"), ("tg_name", "TEXT DEFAULT ''"), ("tg_code", "TEXT DEFAULT ''"), ("ntf", "TEXT DEFAULT ''"), ("look", "TEXT DEFAULT ''")):
        if c not in have:                     # особисті сповіщення: чат із ботом, одноразовий код, що вимкнено; look — вигляд кабінету
            conn.execute("ALTER TABLE staff ADD COLUMN %s %s" % (c, decl))
    conn.execute("""CREATE TABLE IF NOT EXISTS staff_inv(
        h TEXT PRIMARY KEY, staff TEXT, created REAL, used INTEGER DEFAULT 0)""")
    conn.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)")
    clients_table(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS web_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT, booking_id INTEGER, kind TEXT,
        old_slot TEXT, by TEXT, created TEXT, done INTEGER DEFAULT 0)""")
    have = {r[1] for r in conn.execute("PRAGMA table_info(bookings)")}
    for c, decl in PAY_COLS:
        if have and c not in have:
            conn.execute("ALTER TABLE bookings ADD COLUMN %s %s" % (c, decl))


# ─── база клієнтів: одна картка на номер телефону ─────────────────────
CLIENTS_SQL = """CREATE TABLE IF NOT EXISTS clients(
    id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT UNIQUE, name TEXT,
    username TEXT, chat_id INTEGER, ig TEXT, sex TEXT, source TEXT,
    first_seen TEXT, note TEXT, note_by TEXT, note_at TEXT, tg_name TEXT)"""


def clients_table(conn):
    conn.execute(CLIENTS_SQL)
    have = {r[1] for r in conn.execute("PRAGMA table_info(clients)")}
    for c in ("tg_name", "added_by"):
        if c not in have:
            conn.execute("ALTER TABLE clients ADD COLUMN %s TEXT" % c)


def pkey(phone):
    """Ключ клієнта — останні 9 цифр номера (067…, +38067…, 38067… — одна людина)."""
    d = re.sub(r"\D", "", str(phone or ""))
    return d[-9:] if len(d) >= 9 else ""


def name_note(said, base, comment="", strict=False):
    """Відомий номер, але клієнт назвався інакше: імʼя лишаємо з картки, а його слова дописуємо в коментар.
    Без strict «Петро» для «Петро Коваль» — те саме імʼя."""
    words = lambda s: re.findall(r"[^\W\d_]+", str(s or "").lower())
    a, b = words(said), words(base)
    if not a or not b or (a == b if strict else set(a) <= set(b)):
        return comment or ""
    return "\n".join(x for x in ((comment or "").strip(), "Клієнт вказав імʼя: %s" % str(said).strip()[:80]) if x)


def client_touch(conn, name, phone, username="", chat_id=0, source="", when="", tg_name=""):
    """Новий клієнт — створюємо; відомий — дописуємо порожні поля.

    Повертає імʼя з бази: воно одне скрізь (бот, сайт, кабінет).
    """
    clients_table(conn)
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
            chat_id, username, tg_name = 0, "", ""
    r = conn.execute("SELECT * FROM clients WHERE phone=?", (k,)).fetchone()
    if r:
        conn.execute("UPDATE clients SET"
                     " name = CASE WHEN COALESCE(name,'')='' THEN ? ELSE name END,"
                     # нік у Telegram люди міняють — тримаємо останній
                     " username = CASE WHEN ?<>'' THEN ? ELSE username END,"
                     " tg_name = CASE WHEN ?<>'' THEN ? ELSE tg_name END,"
                     " chat_id = CASE WHEN COALESCE(chat_id,0)=0 THEN ? ELSE chat_id END"
                     " WHERE phone=?", (name, username, username, tg_name, tg_name, chat_id, k))
        return r[2] or name
    conn.execute("INSERT INTO clients(phone, name, username, chat_id, source, tg_name, first_seen)"
                 " VALUES(?,?,?,?,?,?,?)",
                 (k, name, username, chat_id, source, tg_name,
                  when or time.strftime("%Y-%m-%dT%H:%M:%S")))
    return name


def client_name(conn, phone):
    clients_table(conn)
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
    clients_table(conn)
    for r in conn.execute("SELECT * FROM bookings WHERE status!='cancelled' ORDER BY id").fetchall():
        client_touch(conn, r["name"], r["phone"], r["username"] if "username" in r.keys() else "",
                     r["chat_id"] or 0, source_of(r), r["created"] or r["slot"] or "")


def rw(clients, name):
    conn = sqlite3.connect(db_path(clients, name), timeout=15)
    conn.row_factory = sqlite3.Row
    for i in (1, 2, 3):
        try:
            ensure(conn)
            break
        except sqlite3.OperationalError as e:    # нову колонку щойно додав інший потік або бот — перевіряємо ще раз
            if "duplicate column" not in str(e) or i == 3:
                raise
    return conn


def new_login(clients, name, uid, staff="boss"):
    """Одноразовий ключ входу на 10 хвилин: від бота (лише власнику) або після коду з пошти."""
    tok = secrets.token_urlsafe(24)
    conn = rw(clients, name)
    try:
        conn.execute("DELETE FROM web_login WHERE created < ?", (time.time() - 86400,))
        conn.execute("INSERT INTO web_login(token, uid, created, staff) VALUES(?,?,?,?)",
                     (tok, int(uid), time.time(), staff))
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
        r = conn.execute("SELECT uid, created, used, staff FROM web_login WHERE token=?",
                         (tok,)).fetchone()
        if not r or r["used"] or time.time() - r["created"] > LOGIN_TTL:
            return None
        cur = conn.execute("UPDATE web_login SET used=1 WHERE token=? AND used=0", (tok,))
        if cur.rowcount != 1:
            return None
        sid = secrets.token_urlsafe(32)
        conn.execute("INSERT INTO web_sess(sid, uid, created, staff) VALUES(?,?,?,?)",
                     (sid, r["uid"], time.time(), r["staff"]))
        conn.commit()
        return sid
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
                            "status", "username", "comment", "source", "chat_id",
                            "discount", "price_full", "pay_said", "pay_till", "refund",
                            "miss", "rating", "rating_text", "rated_at", "text_hide", "sure", "rec", "rec_ask")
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
    """Зайнятий час дня по майстрах; skip — запис, який переносимо."""
    return slots.busy_of([r for r in W.rows_for(name, day + "T00:00", day + "T23:59") if r["status"] != "cancelled"],
                         cfg, skip)


def check_time(cfg, W, name, day, hhmm, sid, mid, skip=None):
    """Вільна година під послугу й майстра. Повертає iso-слот або None."""
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(day or "")) or \
            not re.match(r"^\d{2}:\d{2}$", str(hhmm or "")):
        return None
    m = slots.master_by_id(cfg, mid) if mid else None
    b = busy(cfg, W, name, day, skip)
    free = slots.free_times(cfg, day, m, sid, b.get(mid or ""),
                            W.now_of(cfg), W.tz_of(cfg), lead=0)
    want = [iso for iso, label in free if label == hhmm]
    return want[0] if want else None


def info(cfg, W, name, me):
    svc = []
    for sv in cfg.get("services") or []:
        svc.append({"id": sv.get("id"), "name": sv.get("name"),
                    "price": str(sv.get("price", "")),
                    "minutes": slots.duration_of(cfg, sv.get("id"))})
    ms = []
    for m in cfg.get("masters") or []:
        ms.append({"id": m.get("id"), "name": m.get("name"),
                   "short": (m.get("name") or "").split(" ")[0],
                   "role": m.get("role", ""),
                   "services": {k: str(v) for k, v in (m.get("services") or {}).items()},
                   "mins": {k: slots.duration_of(cfg, k, m) for k in (m.get("services") or {})},
                   "workdays": slots.schedule_of(cfg, m)[0], "from": slots.schedule_of(cfg, m)[1],
                   "to": slots.schedule_of(cfg, m)[2]})
    off = [{"id": m.get("id"), "name": m.get("name"), "short": (m.get("name") or "").split(" ")[0],
            "role": m.get("role", ""), "services": {k: str(v) for k, v in (m.get("services") or {}).items()},
            "mins": {k: slots.duration_of(cfg, k, m) for k in (m.get("services") or {})}}
           for m in cfg.get("_off") or []]
    n = W.now_of(cfg)
    return {"off": off, "business": cfg.get("business", ""), "niche": cfg.get("niche", ""),
            "me": {"id": me["id"], "name": me["name"], "role": me["role"], "sex": me["sex"], "mail": me["email"], "phone": me["phone"]},
            "services": svc, "masters": ms, "today": n.date().isoformat(),
            "step": slots.step_minutes(cfg),
            "tz": cfg.get("timezone") or "Europe/Kyiv",
            "workdays": [i for i, x in enumerate(slots.biz_week(cfg)) if x], "rules": rules_for(cfg, me["role"]),
            "from": cfg.get("work_start", "10:00"), "to": cfg.get("work_end", "20:00"),
            "bot": W.setting_of(name, "bot_username"),
            "site": "/%s/site/" % name}


def rules_for(cfg, role):
    """Реквізити бачить лише власник; решті досить назв способів."""
    r = slots.rules_now(cfg)
    if role == "owner" or (role == "admin" and r["adm"]["pay"]):
        return r if role == "owner" else dict(r, mail="")
    p = dict(r["pay"])
    for k in slots.PAY_NAMES:
        p[k] = {x: (v if x == "on" else "") for x, v in p[k].items()}
    return dict(r, pay=p, mail="")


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
    if (cfg.get("masters") or cfg.get("_off")) and m is None:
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
    conn = rw(W.CLIENTS, name)
    try:
        cost = slots.loyal_price(cfg, conn, W.price_for(cfg, sid, mid), phone,
                                 W.now_of(cfg).isoformat(timespec="minutes"))
    finally:
        conn.close()
    if body.get("price") not in (None, ""):              # ціну для цього запису вписали вручну
        cost = {"price": _money(body.get("price")), "discount": 0, "price_full": ""}
    full = W.money_digits(cost["price"])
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
        "price": cost["price"], "discount": cost["discount"], "price_full": cost["price_full"],
        "minutes": slots.duration_of(cfg, sid, m),
        "paid": paid, "deposit": dep,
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
        r = conn.execute("SELECT slot, status, deposit, paid, pay_said FROM bookings WHERE id=?", (bid,)).fetchone()
        if not r:
            return 404, {"error": "Немає такого запису."}
        if r["status"] != "new":
            return 409, {"error": "Цей запис уже не активний."}
        conn.execute("UPDATE bookings SET status='cancelled', refund=? WHERE id=?",
                     (refund_of(cfg, r, W.now_of(cfg)), bid))
        event(conn, bid, "cancel", r["slot"], by)
        conn.commit()
    finally:
        conn.close()
    return 200, {"ok": True}


def refund_of(cfg, r, now):
    """Що робити з передоплатою скасованого запису: 0 — грошей не було, 1 — повернути (вчасно), 2 — вирішує заклад."""
    if not (r["deposit"] or 0) or not (r["paid"] or r["pay_said"]):
        return 0
    try:
        at = datetime.fromisoformat(r["slot"])
        if at.tzinfo is None and now.tzinfo:
            at = at.replace(tzinfo=now.tzinfo)
    except (TypeError, ValueError):
        return 2
    return 1 if at - now >= timedelta(hours=slots.cancel_hours(cfg)) else 2


def do_miss(cfg, W, name, body, by):
    """«Не прийшов» / «Прийшов» — одним натисканням, щойно почався візит. _mid — майстер міняє лише свої записи."""
    try:
        bid = int(body.get("id"))
    except (TypeError, ValueError):
        return 400, {"error": "Немає такого запису."}
    on, mid = 1 if body.get("on") else 0, body.get("_mid") or ""
    conn = rw(W.CLIENTS, name)
    try:
        r = conn.execute("SELECT slot, status, master_id FROM bookings WHERE id=?", (bid,)).fetchone()
        if not r or r["status"] != "new" or (mid and r["master_id"] != mid):
            return 404, {"error": "Немає такого запису."}
        if r["slot"] > W.now_of(cfg).isoformat(timespec="minutes"):
            return 400, {"error": "Візит ще не почався."}
        conn.execute("UPDATE bookings SET miss=? WHERE id=?", (on, bid))
        event(conn, bid, "miss", r["slot"], by)
        conn.commit()
    finally:
        conn.close()
    return 200, {"ok": True}


def do_text(cfg, W, name, body, by):
    """Сховати чи показати на сайті текст відгуку. Сама оцінка лишається завжди."""
    try:
        bid = int(body.get("id"))
    except (TypeError, ValueError):
        return 400, {"error": "Немає такого відгуку."}
    conn = rw(W.CLIENTS, name)
    try:
        conn.execute("UPDATE bookings SET text_hide=? WHERE id=? AND rating IS NOT NULL", (1 if body.get("hide") else 0, bid))
        conn.commit()
    finally:
        conn.close()
    return 200, {"ok": True}


REV_MIN = 3                                  # загальну оцінку показуємо від трьох, щоб одна випадкова не псувала сторінку


def reviews(clients, name, top=20):
    """Для сайту: {майстер: {avg, n, list: [{s, name, d, t}]}}. Тексти старих відгуків (без rated_at) не показуємо:
    тоді клієнтам обіцяли, що їх прочитає лише власник."""
    conn = rw(clients, name)
    try:
        got = conn.execute("SELECT master_id, rating, name, slot, rated_at, rating_text, text_hide FROM bookings"
                           " WHERE rating IS NOT NULL AND status='new' AND IFNULL(miss,0)=0 ORDER BY slot DESC").fetchall()
    finally:
        conn.close()
    out = {}
    for r in got:
        x = out.setdefault(r["master_id"] or "", {"sum": 0, "n": 0, "list": []})
        x["sum"] += r["rating"]
        x["n"] += 1
        if len(x["list"]) < top:
            x["list"].append({"s": r["rating"], "name": (r["name"] or "").split(" ")[0][:20], "d": (r["slot"] or "")[:10],
                              "t": (r["rating_text"] or "") if r["rated_at"] and not r["text_hide"] else ""})
    for x in out.values():
        x["avg"] = round(x.pop("sum") / x["n"] + 1e-9, 1) if x["n"] >= REV_MIN else 0
    return out


_revs = {}


def rev(clients, name):
    """Відбиток записів: змінився — кабінет перечитує список. Поки файл бази не чіпали, базу не відкриваємо."""
    path = os.path.join(clients, name, "zayavky.db")
    key = tuple((os.stat(p).st_mtime_ns, os.stat(p).st_size) if os.path.exists(p) else 0 for p in (path, path + "-wal"))
    hit = _revs.get(path)
    if hit and hit[0] == key:
        return hit[1]
    conn = rw(clients, name)
    try:
        since = (date.today() - timedelta(days=180)).isoformat()
        got = conn.execute("SELECT id, status, slot, master_id, name, phone, price, deposit, paid, pay_said, refund,"
                           " miss, rating, rating_text, text_hide, sure, rec, rec_ask"
                           " FROM bookings WHERE slot >= ? ORDER BY id", (since,)).fetchall()
        v = "%08x" % zlib.crc32(repr([tuple(r) for r in got]).encode("utf-8"))
    finally:
        conn.close()
    _revs[path] = (key, v)
    return v


def do_pay(cfg, W, name, body, by):
    """Власник чи адміністратор вирішує щодо грошей: ok — надійшли, no — попросити квитанцію, back — повернув, keep — не повертаю."""
    do = body.get("do")
    try:
        bid = int(body.get("id"))
    except (TypeError, ValueError):
        return 400, {"error": "Немає такого запису."}
    now = W.now_of(cfg)
    conn = rw(W.CLIENTS, name)
    try:
        r = conn.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
        if not r or not (r["deposit"] or 0):
            return 404, {"error": "Немає такої передоплати."}
        if do in ("back", "keep"):
            n = conn.execute("UPDATE bookings SET refund=? WHERE id=? AND refund IN (1, 2)",
                             (3 if do == "back" else 4, bid)).rowcount
            kind = "refund" if do == "back" else ""
        elif do == "ok" and r["paid"]:                   # встигли в боті або інший працівник
            return 200, {"ok": True, "already": True}
        elif do == "ok":
            n = conn.execute("UPDATE bookings SET paid=1, paid_at=? WHERE id=? AND paid=0 AND status='new'",
                             (now.isoformat(timespec="seconds"), bid)).rowcount
            kind = "payok"
        elif do == "no":
            n = conn.execute("UPDATE bookings SET pay_said=NULL, pay_till=?, rec_ask=? WHERE id=? AND paid=0 AND status='new'"
                             " AND pay_said IS NOT NULL", (slots.pay_deadline(now, r["slot"]), now.isoformat(timespec="seconds"), bid)).rowcount
            kind = "payno"
        else:
            return 400, {"error": "Невідома дія."}
        if not n and do == "ok":                         # тієї ж миті підтвердили в боті
            z = conn.execute("SELECT paid FROM bookings WHERE id=?", (bid,)).fetchone()
            if z and z["paid"]:
                return 200, {"ok": True, "already": True}
        if not n:
            return 409, {"error": "Цей запис уже змінили. Оновіть сторінку."}
        if kind:
            event(conn, bid, kind, r["slot"], by)
        conn.commit()
    finally:
        conn.close()
    return 200, {"ok": True}


def do_price(cfg, W, name, body, by):
    """Власник чи адміністратор виправляє суму візиту: її бере статистика й картка клієнта."""
    try:
        bid, n = int(body.get("id")), int(body.get("price"))
    except (TypeError, ValueError):
        return 400, {"error": "Впишіть суму числом."}
    if not 0 <= n <= 1000000:
        return 400, {"error": "Сума — від 0 до 1 000 000."}
    conn = rw(W.CLIENTS, name)
    try:
        r = conn.execute("SELECT deposit, paid FROM bookings WHERE id=? AND status='new'", (bid,)).fetchone()
        if not r:
            return 404, {"error": "Немає такого запису."}
        if (r["deposit"] or 0) > n:
            return 400, {"error": "Сума не може бути меншою за передоплату."}
        conn.execute("UPDATE bookings SET price=?, price_full='', discount=0 WHERE id=?", (_money(n) or "0 ₴", bid))
        conn.commit()
    finally:
        conn.close()
    return 200, {"ok": True}


def take_receipt(conn, bid, fn, now_iso):
    """Квитанція надійшла: запис знову чекає на рішення закладу й сам не зникає. False — вже оплачено або знято."""
    return conn.execute("UPDATE bookings SET rec=?, rec_ask=NULL, pay_said=? WHERE id=? AND status='new' AND IFNULL(paid,0)=0"
                        " AND deposit>0", (fn, now_iso, bid)).rowcount > 0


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
    same = mid == (b.get("master_id") or "")
    does = m is None or sid in (m.get("services") or {})
    if not does and not same:                # свій уже прийнятий запис майстер може перенести завжди
        return 400, {"error": "Цей майстер не робить цю послугу."}
    slot = check_time(cfg, W, name, body.get("day"), body.get("time"), sid, mid, skip=bid)
    if slot:
        price, full = b.get("price"), b.get("price_full") or ""
        if not same and does:                            # інший майстер — його ціна, знижка клієнта та сама
            price = W.price_for(cfg, sid, mid) or price
            cut = slots.cut_price(price, b.get("discount") or 0)
            price, full = (cut, price) if cut else (price, "")
        conn = rw(W.CLIENTS, name)
        try:
            conn.execute("UPDATE bookings SET slot=?, master_id=?, master_name=?, price=?, price_full=?, minutes=?, sure=0"
                         " WHERE id=? AND status='new'",
                         (slot, mid, (m or {}).get("name", ""), price, full,
                          slots.duration_of(cfg, sid, m), bid))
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
    if not ms and cfg.get("_off"):
        return []
    if not ms:
        return [{"id": "", "name": cfg.get("business", ""),
                 "times": [t[1] for t in slots.free_times(cfg, day, None, sid, b.get(""), n, z, lead=0)]}]
    out = []
    for m in ms:
        if mid and m.get("id") != mid:
            continue
        if sid and sid not in (m.get("services") or {}) and not (skip and mid):
            continue
        t = slots.free_times(cfg, day, m, sid, b.get(m.get("id") or ""), n, z, lead=0)
        out.append({"id": m.get("id"), "name": m.get("name"), "times": [x[1] for x in t]})
    return out


def clients_of(conn, mid):
    """Телефони клієнтів майстра: хто в нього записувався або кого він додав сам."""
    out = {pkey(r[0]) for r in conn.execute("SELECT DISTINCT phone FROM bookings WHERE master_id=?", (mid,))}
    out |= {r[0] for r in conn.execute("SELECT phone FROM clients WHERE added_by=?", (mid,))}
    return out - {""}


def clients_list(clients, name, mid="", now=""):
    conn = rw(clients, name)
    try:
        sync_clients(conn)
        conn.commit()
        mine = clients_of(conn, mid) if mid else None
        vis = {}                                         # візити, що вже відбулися, і гроші за них — за весь час
        for ph, pr, ms, n in conn.execute("SELECT phone, price, IFNULL(miss,0), COUNT(*) FROM bookings"
                                          " WHERE status='new' AND slot < ? GROUP BY phone, price, IFNULL(miss,0)", (now,)):
            x = vis.setdefault(pkey(ph), [0, 0, 0])
            if ms:
                x[2] += n
                continue
            x[0] += n
            x[1] += n * int(re.sub(r"\D", "", pr or "") or 0)
        no = (0, 0, 0)
        return [dict(r, vis=vis.get(r["phone"], no)[0], spent=vis.get(r["phone"], no)[1],
                     missn=vis.get(r["phone"], no)[2]) for r in conn.execute("SELECT * FROM clients ORDER BY id")
                if mine is None or r["phone"] in mine]
    finally:
        conn.close()


def do_note(cfg, W, name, body, by):
    k = pkey(body.get("phone"))
    note = str(body.get("note") or "").strip()[:400]
    conn = rw(W.CLIENTS, name)
    try:
        if body.get("_mid") and k not in clients_of(conn, body["_mid"]):
            return 403, {"error": "Це не ваш клієнт."}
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
            return 409, {"error": "Цей номер уже в базі закладу." if body.get("_mid") else
                         "Цей номер уже в базі: %s." % (r[0] or "без імені")}
        conn.execute("INSERT INTO clients(phone, name, username, ig, sex, source, first_seen,"
                     " note, note_by, note_at, added_by) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     (k, who, str(body.get("tg") or "").strip().lstrip("@")[:40],
                      str(body.get("ig") or "").strip().lstrip("@")[:40],
                      "ж" if body.get("sex") == "ж" else "ч", "manual",
                      time.strftime("%Y-%m-%dT%H:%M:%S"),
                      str(body.get("note") or "").strip()[:400], by,
                      time.strftime("%Y-%m-%dT%H:%M:%S"), body.get("_mid") or ""))
        conn.commit()
    finally:
        conn.close()
    return 200, {"ok": True}


# ─── вміст сторінки: чернетка й опублікована версія ─────────────────
# Зберігаються в settings бази закладу (page_draft / page_pub), JSON.
PAGE_TXT = {"name": 60, "sub": 40, "city": 40, "street": 80, "how": 300, "lead": 200,
            "about": 300, "ctaT": 80, "galSub": 120}
MEDIA_FN = re.compile(r"^[a-f0-9]{16}(-[sml]|-poster)?\.(webp|mp4)$")


def _kv_get(conn, key):
    conn.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)")
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    try:
        return json.loads(r[0]) if r and r[0] else None
    except ValueError:
        return None


def _kv_put(conn, key, val):
    conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)",
                 (key, json.dumps(val, ensure_ascii=False)))


def page_defaults(cfg):
    """Перший запуск: те, що вже відомо з налаштувань бота."""
    ct = cfg.get("contacts")
    raw = ct.get("phone") if isinstance(ct, dict) else (ct if isinstance(ct, str) else "")
    src = str(cfg.get("phone") or raw or "")
    m = re.search(r"\+?3?8?0[\d\s\-()]{9,16}", src)          # перший номер у тексті контактів
    ph = re.sub(r"\D", "", m.group(0)) if m else ""
    return {"name": cfg.get("business", ""), "sub": "", "city": "", "street": "", "how": "",
            "lead": "", "about": "", "ctaT": "", "phone": ph[-9:] if len(ph) >= 9 else "",
            "ig": "", "tg": "", "galSub": "", "faq": [], "logo": None, "hero": None,
            "detail": None, "gal": [], "pin": None, "tpl": 1, "heroPos": "center", "detailPos": "center",
            "th": None, "acc": None, "rad": None, "fnt": None, "cov": "photo", "svcph": {}}


# «Вигляд» сторінки: тільки те, що пропонує кабінет
LOOK_TH = ("lis", "vuh", "nich", "tern", "vyno", "smar", "papir", "moloko", "pisok", "nebo", "myata", "kvit", "tsyr")
LOOK_RAD = (2, 4, 14, 999)
LOOK_FNT = ("'Commissioner',system-ui,sans-serif", "'Fixel Text'", "system-ui, sans-serif",
            "Georgia, serif", "'Trebuchet MS', sans-serif")
LOOK_COV = ("photo", "grad", "flat", "none")


def _media_ok(media_dir, m):
    if not isinstance(m, dict):
        return None
    src = m.get("src") if isinstance(m.get("src"), dict) else {}
    out = {}
    for k in ("s", "m", "l"):
        fn = src.get(k)
        if fn and MEDIA_FN.match(fn) and os.path.isfile(os.path.join(media_dir, fn)):
            out[k] = fn
    if not out:
        return None
    return {"id": str(m.get("id", ""))[:16], "src": out}


def page_clean(cfg, media_dir, d):
    """Чернетка з кабінету → тільки дозволені поля, обрізані до меж."""
    if not isinstance(d, dict):
        raise ValueError("Неправильні дані сторінки.")
    out = page_defaults(cfg)
    for k, n in PAGE_TXT.items():
        out[k] = re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(d.get(k) or "")).strip()[:n]
    ph = re.sub(r"\D", "", str(d.get("phone") or ""))
    out["phone"] = ph[-9:] if len(ph) >= 9 else ""
    ig = str(d.get("ig") or "").strip().replace("https://", "").replace("instagram.com/", "").lstrip("@").strip("/")
    out["ig"] = ig if re.match(r"^[A-Za-z0-9._]{1,30}$", ig) else ""
    tg = str(d.get("tg") or "").strip().replace("https://", "").replace("t.me/", "").lstrip("@").strip("/")
    out["tg"] = tg if re.match(r"^[A-Za-z][A-Za-z0-9_]{4,31}$", tg) else ""
    faq = []
    for f in (d.get("faq") or [])[:20]:
        if isinstance(f, dict):
            q, a = str(f.get("q") or "").strip()[:150], str(f.get("a") or "").strip()[:600]
            if q or a:
                faq.append({"q": q, "a": a})
    out["faq"] = faq
    for k in ("logo", "hero", "detail"):
        out[k] = _media_ok(media_dir, d.get(k))
    if d.get("logo") == 1:
        out["logo"] = 1                          # знак із дизайну сторінки
    for k in ("hero", "detail"):
        if d.get(k) == "none":
            out[k] = "none"                      # фото прибрали свідомо — на сторінці однотонний фон
    for k in ("heroPos", "detailPos"):
        out[k] = d.get(k) if d.get(k) in ("top", "center", "bottom") else "center"
    out["gal"] = [m for m in (_media_ok(media_dir, x) for x in (d.get("gal") or [])[:12]) if m]
    pin = d.get("pin")
    try:
        out["pin"] = {"lat": round(float(pin["lat"]), 6), "lng": round(float(pin["lng"]), 6)} if pin else None
        if out["pin"] and not (-90 <= out["pin"]["lat"] <= 90 and -180 <= out["pin"]["lng"] <= 180):
            out["pin"] = None
    except (TypeError, ValueError, KeyError):
        out["pin"] = None
    try:
        tpl = int(d.get("tpl") or 1)
    except (TypeError, ValueError):
        tpl = 1
    out["tpl"] = tpl if 1 <= tpl <= 8 else 1
    out["th"] = d.get("th") if d.get("th") in LOOK_TH else None
    acc = str(d.get("acc") or "")
    out["acc"] = acc.upper() if re.match(r"^#[0-9A-Fa-f]{6}$", acc) else None
    out["rad"] = d.get("rad") if isinstance(d.get("rad"), int) and d.get("rad") in LOOK_RAD else None
    out["fnt"] = d.get("fnt") if d.get("fnt") in LOOK_FNT else None
    out["cov"] = d.get("cov") if d.get("cov") in LOOK_COV else "photo"
    sp = {}
    if isinstance(d.get("svcph"), dict):
        for k, m in list(d["svcph"].items())[:40]:
            ok = _media_ok(media_dir, m)
            if ok and isinstance(k, str) and k.strip():
                sp[k.strip()[:80]] = ok
    out["svcph"] = sp
    return out


def page_state(clients, name, cfg):
    conn = rw(clients, name)
    try:
        pub = _kv_get(conn, "page_pub")
        saved = _kv_get(conn, "page_draft")
        draft = saved or pub or page_defaults(cfg)
        # fresh: ще нічого не зберігали — кабінет стартує з текстів дизайну
        return {"draft": draft, "pub": pub, "dirty": saved is not None and draft != pub, "fresh": saved is None and pub is None}
    finally:
        conn.close()


def page_save(clients, name, cfg, d):
    clean = page_clean(cfg, os.path.join(clients, name, "media"), d)
    conn = rw(clients, name)
    try:
        _kv_put(conn, "page_draft", clean)
        conn.commit()
        pub = _kv_get(conn, "page_pub")
    finally:
        conn.close()
    return {"draft": clean, "pub": pub, "dirty": clean != pub}


def page_publish(clients, name, cfg, by):
    conn = rw(clients, name)
    try:
        draft = _kv_get(conn, "page_draft")
        if draft is None:
            return {"draft": None, "pub": _kv_get(conn, "page_pub"), "dirty": False}
        _kv_put(conn, "page_pub", draft)
        _kv_put(conn, "page_pub_meta", {"by": by, "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        conn.commit()
        return {"draft": draft, "pub": draft, "dirty": False}
    finally:
        conn.close()


def page_undo(clients, name, cfg):
    conn = rw(clients, name)
    try:
        pub = _kv_get(conn, "page_pub")
        conn.execute("DELETE FROM settings WHERE key='page_draft'")
        conn.commit()
        draft = pub or page_defaults(cfg)
        return {"draft": draft, "pub": pub, "dirty": draft != pub}
    finally:
        conn.close()


def page_public(clients, name):
    """Для сайту: лише опубліковане. Нічого — сайт показує тексти дизайну."""
    path = db_path(clients, name)
    if not os.path.isfile(path):
        return None
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
    try:
        r = conn.execute("SELECT value FROM settings WHERE key='page_pub'").fetchone()
        return json.loads(r[0]) if r and r[0] else None
    except (sqlite3.OperationalError, ValueError):
        return None
    finally:
        conn.close()


# ─── «Моє портфоліо»: картки людей (про себе, графік, видимість, роботи) ─────
# Одне значення в settings («port»): {prof: {імʼя: {...}}, mh: {...}, vis: {...}, sexes: {...}}.
# Ключ — імʼя людини в кабінеті (як у дизайні). Зміни видно одразу, без «Опублікувати».
PORT_TXT = {"disp": 60, "spec": 80, "exp": 60, "bio": 300}
PORT_WMAX = 24


def _nm(k):
    k = re.sub(r"[\x00-\x1f]", "", str(k or "")).strip()[:60]
    return k or None


def _fn_ok(media_dir, fn):
    return isinstance(fn, str) and MEDIA_FN.match(fn) and os.path.isfile(os.path.join(media_dir, fn))


def _work_ok(media_dir, w):
    if not isinstance(w, dict):
        return None
    k = w.get("k")
    out = {"id": re.sub(r"[^A-Za-z0-9_-]", "", str(w.get("id") or ""))[:20] or "w", "k": k}
    if k == "photo":
        m = _media_ok(media_dir, w)
        if not m:
            return None
        out["src"] = m["src"]
    elif k == "video":
        if not (_fn_ok(media_dir, w.get("v")) and str(w.get("v")).endswith(".mp4")):
            return None
        out["v"] = w["v"]
        out["p"] = w.get("p") if _fn_ok(media_dir, w.get("p")) else ""
    elif k == "ba":
        a, b = _media_ok(media_dir, w.get("a")), _media_ok(media_dir, w.get("b"))
        if not (a and b):
            return None
        out["a"], out["b"] = {"src": a["src"]}, {"src": b["src"]}
    else:
        return None
    for d in ("w", "h"):
        try:
            v = int(w.get(d) or 0)
            if 0 < v < 20000:
                out[d] = v
        except (TypeError, ValueError):
            pass
    return out


def port_clean(media_dir, d):
    if not isinstance(d, dict):
        raise ValueError("Неправильні дані портфоліо.")
    out = {"prof": {}, "mh": {}, "vis": {}, "sexes": {}}
    for nm, p in list((d.get("prof") or {}).items())[:40]:
        nm = _nm(nm)
        if not nm or not isinstance(p, dict):
            continue
        o = {}
        for k, n in PORT_TXT.items():
            if k in p:
                o[k] = re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(p.get(k) or ""))[:n]
        if "cuts" in p:
            o["cuts"] = re.sub(r"\D", "", str(p.get("cuts") or ""))[:6]
        if "phone" in p:
            o["phone"] = re.sub(r"\D", "", str(p.get("phone") or ""))[-9:]
        for k in ("ig", "tg"):
            if k in p:
                v = str(p.get(k) or "").strip().lstrip("@")
                o[k] = v if re.match(r"^[A-Za-z0-9._]{0,32}$", v) else ""
        if "ava" in p:
            o["ava"] = _media_ok(media_dir, p.get("ava")) if p.get("ava") else None
            if o["ava"]:
                o["ava"] = {"src": o["ava"]["src"]}
        if "works" in p:
            o["works"] = [x for x in (_work_ok(media_dir, w) for w in (p.get("works") or [])[:PORT_WMAX]) if x]
        out["prof"][nm] = o
    for nm, s in list((d.get("mh") or {}).items())[:40]:
        nm = _nm(nm)
        if not nm or not isinstance(s, dict):
            continue
        try:
            dd = [1 if x else 0 for x in s.get("d")][:7]
            ff = [max(0.0, min(24.0, round(float(x) * 2) / 2)) for x in s.get("f")][:7]
            tt = [max(0.0, min(24.0, round(float(x) * 2) / 2)) for x in s.get("t")][:7]
        except (TypeError, ValueError):
            continue
        if len(dd) == len(ff) == len(tt) == 7:
            out["mh"][nm] = {"d": dd, "f": ff, "t": tt}
    for nm, v in list((d.get("vis") or {}).items())[:40]:
        if _nm(nm):
            out["vis"][_nm(nm)] = bool(v)
    for nm, v in list((d.get("sexes") or {}).items())[:40]:
        if _nm(nm) and v in ("ч", "ж"):
            out["sexes"][_nm(nm)] = v
    return out


def port_get(clients, name):
    conn = rw(clients, name)
    try:
        return _kv_get(conn, "port") or {"prof": {}, "mh": {}, "vis": {}, "sexes": {}}
    finally:
        conn.close()


def port_save(clients, name, d):
    """d — лише змінене: {prof: {імʼя: {поле: значення}}, mh: …}. Решта в базі не чіпається,
    тож двоє людей можуть зберігати одночасно й не затирати одне одного."""
    patch = port_clean(os.path.join(clients, name, "media"), d)
    conn = rw(clients, name)
    try:
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")      # читання й запис — одним кроком
        cur = _kv_get(conn, "port") or {}
        for part in ("prof", "mh", "vis", "sexes"):
            box = cur.setdefault(part, {})
            for nm, v in patch[part].items():
                if part == "prof":
                    box.setdefault(nm, {}).update(v)
                else:
                    box[nm] = v
        _kv_put(conn, "port", cur)
        conn.commit()
    finally:
        conn.close()
    return cur


def port_public(clients, name):
    path = db_path(clients, name)
    if not os.path.isfile(path):
        return None
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
    try:
        r = conn.execute("SELECT value FROM settings WHERE key='port'").fetchone()
        return json.loads(r[0]) if r and r[0] else None
    except (sqlite3.OperationalError, ValueError):
        return None
    finally:
        conn.close()


# ─── «Налаштування»: графік закладу і правила запису ─────────────────────────
RULE_N = (("ahead", 1, 365, "Запис наперед — від 1 до 365 днів."),
          ("lead", 0, 1440, "Запис закривається — не раніше ніж за 24 години."),
          ("cancel", 1, 24, "Скасування — від 1 до 24 годин до візиту."),
          ("step", 5, 120, "Інтервал між годинами — від 5 до 120 хвилин."),
          ("gap", 0, 60, "Перерва на прибирання — до 60 хвилин."),
          ("lim", 0, 10, "Одночасних записів у клієнта — від 1 до 10."))
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$|^24:00$")


def rules_clean(d):
    try:
        days = [[1 if x[0] else 0, str(x[1]), str(x[2])] for x in d["days"]]
        out = {"days": days, "mode": "svc" if d.get("mode") == "svc" else "fix"}
        if len(days) != 7 or not all(HHMM.match(t) for x in days for t in x[1:]):
            raise ValueError
        nums = [(k, int(d[k]), lo, hi, txt) for k, lo, hi, txt in RULE_N]
    except (KeyError, IndexError, TypeError, ValueError):
        raise Refuse("Неправильні дані. Оновіть сторінку й спробуйте ще раз.")
    if any(x[0] and x[1] >= x[2] for x in days):
        raise Refuse("Заклад має закриватися пізніше, ніж відкривається.")
    for k, n, lo, hi, txt in nums:
        if not lo <= n <= hi:
            raise Refuse(txt)
        out[k] = n
    try:
        loy = d.get("loy") or {}
        tiers = [[int(n), int(p)] for n, p in loy.get("tiers") or []]
        on = 1 if loy.get("on") else 0
    except (TypeError, ValueError, AttributeError):
        raise Refuse("Знижка: впишіть кількість візитів і відсоток числами.")
    if len(tiers) > 4 or any(not (1 <= n <= 999 and 1 <= p <= 50) for n, p in tiers):
        raise Refuse("Знижка — від 1 до 50 %, не більше чотирьох сходинок.")
    if any(b[0] <= a[0] or b[1] <= a[1] for a, b in zip(tiers, tiers[1:])):
        raise Refuse("Кожна наступна сходинка — більше візитів і більша знижка.")
    if on and not tiers:
        raise Refuse("Додайте хоча б одну сходинку знижки або вимкніть її.")
    out["loy"] = {"on": on, "tiers": tiers}
    out["pay"] = pay_clean(d.get("pay"))
    try:
        fb = d.get("fb") or {}
        out["fb"] = {"on": 1 if fb.get("on") else 0, "min": int(fb.get("min") or 30)}
    except (TypeError, ValueError, AttributeError):
        raise Refuse("Оцінка після візиту: впишіть хвилини числом.")
    if not 5 <= out["fb"]["min"] <= 1440:
        raise Refuse("Оцінка після візиту — від 5 до 1440 хвилин.")
    if d.get("cur", "₴") not in slots.CURS:
        raise Refuse("Оберіть валюту зі списку.")
    out["cur"], out["mail"] = d.get("cur", "₴"), str(d.get("mail") or "").strip().lower()
    if out["mail"] and (len(out["mail"]) > 120 or not re.match(r"^[^\s@]+@[^\s@]+\.[a-z]{2,}$", out["mail"])):
        raise Refuse("Пошта бізнесу: має бути як name@example.com")
    adm = d.get("adm") if isinstance(d.get("adm"), dict) else {}
    out["adm"] = {"int": 1 if adm.get("int") else 0, "pay": 1 if adm.get("pay") else 0, "stat": 1 if adm.get("stat") else 0}
    out["keep"] = 1 if d.get("keep") else 0
    rem = d.get("rem") or slots.rem_rules({})
    try:
        hs = [[1 if on else 0, int(h)] for on, h in rem["h"]]
        out["rem"] = {"on": 1 if rem.get("on") else 0, "h": hs}
    except (TypeError, ValueError, AttributeError, KeyError):
        raise Refuse("Нагадування: впишіть години числом.")
    if len(hs) != 2 or any(not 1 <= h <= 72 for _, h in hs):
        raise Refuse("Нагадування — від 1 до 72 годин до візиту.")
    if hs[0][0] and hs[1][0] and hs[0][1] <= hs[1][1]:
        raise Refuse("Перше нагадування має бути раніше за друге.")
    return out


def card_ok(n):
    """Номер картки: 16 цифр і контрольна сума (Луна) — щоб описка не відправила гроші чужій людині."""
    s = [int(c) for c in n]
    return len(s) == 16 and sum(x if i % 2 else (x * 2 - 9 if x > 4 else x * 2) for i, x in enumerate(s)) % 10 == 0


def iban_ok(v):
    return bool(re.match(r"^UA\d{27}$", v)) and int(v[4:] + "3010" + v[2:4]) % 97 == 1


def pay_clean(d):
    def txt(v, n):
        return re.sub(r"[\x00-\x1f<>]", "", str(v or "")).strip()[:n]
    try:
        out = {"pre": d["pre"] if d["pre"] in ("off", "new", "all") else "off", "kind": "pct" if d["kind"] == "pct" else "fix",
               "fix": int(d["fix"]), "pct": int(d["pct"])}
        c = re.sub(r"\D", "", str(d["card"].get("num") or ""))[:19]
        out["card"] = {"on": 1 if d["card"].get("on") else 0, "num": " ".join(c[i:i + 4] for i in range(0, len(c), 4)),
                       "name": txt(d["card"].get("name"), 80)}
        for k in ("fop", "tov"):
            w = d[k]
            ib = re.sub(r"[^A-Z0-9]", "", str(w.get("iban") or "").upper())[:34]
            out[k] = {"on": 1 if w.get("on") else 0, "name": txt(w.get("name"), 100), "iban": ib,
                      "code": re.sub(r"\D", "", str(w.get("code") or ""))[:10], "purp": txt(w.get("purp"), 160)}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise Refuse("Передоплата: неправильні дані. Оновіть сторінку й спробуйте ще раз.")
    bad = []
    if out["card"]["on"] and not (card_ok(c) and out["card"]["name"]):
        bad.append(("card", "Картка: перевірте номер (16 цифр) і впишіть отримувача."))
    for k, n, ttl, code in (("fop", 10, "ФОП", "ІПН — 10 цифр"), ("tov", 8, "ТОВ", "ЄДРПОУ — 8 цифр")):
        w = out[k]
        if w["on"] and not (w["name"] and len(w["code"]) == n and iban_ok(w["iban"]) and w["purp"]):
            bad.append((k, "%s: перевірте назву, %s, IBAN — UA і 27 цифр, та призначення платежу." % (ttl, code)))
    if bad:                                              # і коли вимкнена: реквізити потрібні для тих, хто двічі не прийшов
        raise Refuse(bad[0][1])
    if out["pre"] != "off" and not any(out[k]["on"] for k in slots.PAY_NAMES):
        raise Refuse("Передоплата: увімкніть хоча б один спосіб — картку, ФОП або ТОВ.")
    if not (1 <= out["fix"] <= 100000 and 1 <= out["pct"] <= 100):
        raise Refuse("Передоплата: сума — від 1 до 100 000, відсоток — від 1 до 100.")
    return out


def rules_save(clients, name, cfg, d, sure, now):
    """Зберігає правила. Якщо новий графік залишає за межами вже наявні записи — спершу повертає їх список."""
    r = rules_clean(d)
    was, new = slots.biz_week(cfg), slots.biz_week(slots.rules_over(cfg, r))

    def out_of(wk, b):
        span = wk[date.fromisoformat(b["slot"][:10]).weekday()]
        a = slots._min(b["slot"][11:16])
        return not span or a < slots._min(span[0]) or a + int(b["minutes"] or 0) > slots._min(span[1])
    conn = rw(clients, name)
    try:
        if not sure and was != new:
            rows = [dict(b) for b in conn.execute(
                "SELECT id, slot, name, minutes FROM bookings WHERE status='new' AND slot >= ? ORDER BY slot", (now,))]
            rows = [b for b in rows if out_of(new, b) and not out_of(was, b)]
            if rows:
                return rows
        _kv_put(conn, "rules", r)
        conn.commit()
        return []
    finally:
        conn.close()


def active_count(conn, phone, now):
    """Скільки майбутніх записів уже тримає цей номер."""
    key = pkey(phone)
    return sum(1 for b in conn.execute("SELECT phone FROM bookings WHERE status='new' AND slot >= ?", (now,))
               if pkey(b[0]) == key) if key else 0


def rec_n(n):
    return "%d %s" % (n, "запис" if n == 1 else "записи" if n < 5 else "записів")


# ─── «Майстри і послуги»: каталог, ціни, тривалість, хто приймає клієнтів ─────
BOSS = {"id": "boss", "name": "Власник"}     # власник теж може приймати клієнтів
SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,24}$")


class Refuse(ValueError):
    """Відмова з поясненням для людини; rows — записи, які заважають."""
    def __init__(self, text, rows=None, what=""):
        ValueError.__init__(self, text)
        self.rows, self.what = rows or [], what


def _money(v):
    d = re.sub(r"\D", "", str(v or ""))[:7]
    return "{:,}".format(int(d)).replace(",", " ") + " ₴" if d else ""


def _mins(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        n = 0
    if not 5 <= n <= 600:
        raise Refuse("Тривалість послуги — від 5 до 600 хвилин.")
    return n


def team_first(cfg):
    """Перша зміна в кабінеті: переносимо те, що зараз у налаштуваннях бота."""
    ms, cat, svc = cfg.get("masters") or [], [], {}
    for s in cfg.get("services") or []:
        sid = s.get("id")
        pr = _money(s.get("price")) or next((_money(m["services"][sid]) for m in ms
                                             if (m.get("services") or {}).get(sid)), "")
        cat.append({"id": sid, "name": s.get("name", ""), "min": slots.duration_of(cfg, sid), "price": pr})
    for m in ms:
        own = m.get("services") or {c["id"]: c["price"] for c in cat}    # без списку — робить усе
        svc[m.get("id")] = {k: {"min": slots.duration_of(cfg, k), "price": _money(v)} for k, v in own.items()}
    return {"cat": cat, "svc": svc, "off": [], "add": []}


def _future(conn, now, where, arg):
    return [dict(r) for r in conn.execute(
        "SELECT id, slot, name, service, master_name FROM bookings WHERE status='new' AND slot >= ? AND "
        + where + " ORDER BY slot", (now, arg))]


def team_save(clients, name, cfg, d, who, now):
    """d — лише змінене: {cat: {id: {name,min,price}|null}, svc: {майстер: {послуга: {min,price}|null}}, off: {майстер: так/ні}}.
    who — "owner" або id майстра: майстер править тільки свої ціни й тривалість."""
    if not isinstance(d, dict):
        raise Refuse("Неправильні дані.")
    pc, ps, po = d.get("cat") or {}, d.get("svc") or {}, d.get("off") or {}
    if who != "owner" and (pc or po or any(k != who for k in ps)):
        raise Refuse("Майстер може змінювати тільки свої послуги.")
    conn = rw(clients, name)
    try:
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        t = _kv_get(conn, "team") or team_first(cfg)
        cat = {c["id"]: c for c in t["cat"]}
        for sid, c in pc.items():                                     # нові й змінені
            if c is None:
                continue
            if not SID_RE.match(str(sid)) or not isinstance(c, dict):
                raise Refuse("Неправильна послуга.")
            nm = re.sub(r"\s+", " ", str(c.get("name") or "")).strip()[:60]
            if not nm:
                raise Refuse("Вкажіть назву послуги.")
            if any(x["name"].casefold() == nm.casefold() and x["id"] != sid and pc.get(x["id"], 1) is not None
                   for x in t["cat"]):
                raise Refuse("Послуга «%s» вже є в каталозі." % nm)
            new = {"id": sid, "name": nm, "min": _mins(c.get("min")), "price": _money(c.get("price"))}
            if sid in cat:
                was = cat[sid]["name"]
                cat[sid].update(new)
                if was != nm:                                         # майбутні записи й фото йдуть за новою назвою
                    conn.execute("UPDATE bookings SET service=? WHERE service=? AND status='new' AND slot >= ?",
                                 (nm, was, now))
                    for key in ("page_draft", "page_pub"):
                        pg = _kv_get(conn, key)
                        if pg and was in (pg.get("svcph") or {}):
                            pg["svcph"][nm] = pg["svcph"].pop(was)
                            _kv_put(conn, key, pg)
            else:
                if len(cat) >= 60:
                    raise Refuse("У каталозі може бути до 60 послуг.")
                cat[sid] = new
                t["cat"].append(new)
        crew = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM staff WHERE gone=0")}
        crew[BOSS["id"]] = BOSS["name"]
        have = {m.get("id") for m in (cfg.get("masters") or []) + (cfg.get("_off") or [])}
        known = have | set(crew)
        for mid, box in ps.items():
            if mid not in known or not isinstance(box, dict):
                raise Refuse("Немає такого майстра.")
            mine = t["svc"].setdefault(mid, {})
            for sid, v in box.items():
                if v is None:
                    mine.pop(sid, None)
                elif sid not in cat:
                    raise Refuse("Немає такої послуги.")
                else:
                    mine[sid] = {"min": _mins(v.get("min")), "price": _money(v.get("price"))}
        for sid in [k for k, c in pc.items() if c is None and k in cat]:
            users = [m for m, box in t["svc"].items() if sid in box and m not in t["off"]]
            if users:
                raise Refuse("Послугу «%s» ще роблять майстри. Спершу приберіть її в них." % cat[sid]["name"])
            rows = _future(conn, now, "service = ?", cat[sid]["name"])
            if rows:
                raise Refuse("На послугу «%s» є майбутні записи. Спершу перенесіть або скасуйте їх."
                             % cat[sid]["name"], rows, "cat:" + sid)
            t["cat"] = [c for c in t["cat"] if c["id"] != sid]
            del cat[sid]
            for box in t["svc"].values():
                box.pop(sid, None)
        for mid, gone in po.items():
            if mid not in known:
                raise Refuse("Немає такого майстра.")
            if gone:
                rows = _future(conn, now, "master_id = ?", mid)
                if rows:
                    raise Refuse("У майстра є майбутні записи. Спершу перенесіть або скасуйте їх.", rows, "off:" + mid)
                if mid not in t["off"]:
                    t["off"].append(mid)
            else:
                t["off"] = [x for x in t["off"] if x != mid]
                if mid not in have and not any(a["id"] == mid for a in t["add"]):
                    t["add"].append({"id": mid, "name": crew[mid]})   # власник чи адміністратор теж приймає
        _kv_put(conn, "team", t)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return t
