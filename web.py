# -*- coding: utf-8 -*-
"""Сторінка розкладу, яку бот відкриває прямо в Telegram.

Один процес обслуговує всіх клієнтів: /<клієнт>/ віддає сторінку,
/<клієнт>/api/... — дані з бази саме цього клієнта.

Хто це відкрив, кажемо не ми, а Telegram: він передає підписаний рядок
initData, підписаний токеном того самого бота. Перевіряємо підпис
токеном із config.json клієнта — отже сторінку неможливо відкрити
чужим посиланням.

Запуск:  python3 web.py <тека з clients/> [порт]
"""
import hashlib
import hmac
import json
import math
import uuid
import os
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import slots                     # ті самі правила розкладу, що й у боті
import kab                       # кабінет працівників на сайті
try:
    import media                 # фото й відео сторінки закладу
except ImportError:              # старий сервер без media.py — решта працює
    media = None

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

HERE = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8443
CLIENTS = os.path.join(HERE, "clients")
PAGE = os.path.join(HERE, "miniapp.html")
MAX_AGE = 24 * 3600          # скільки живе підпис Telegram
SAFE = re.compile(r"^[a-z0-9_-]{1,32}$")


def client_cfg(name):
    if not SAFE.match(name or ""):
        return None
    path = os.path.join(CLIENTS, name, "config.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def check_init_data(init_data, token):
    """Перевірити підпис Telegram і повернути дані користувача.

    Рахунок простий: усі поля, крім hash, сортуються і склеюються,
    ключем служить SHA256 від «WebAppData» та токена бота. Збігся
    підпис — дані справжні; не збігся — це хтось сторонній.
    """
    if not init_data or not token:
        return None
    try:
        pairs = urllib.parse.parse_qsl(init_data, keep_blank_values=True)
    except Exception:
        return None
    got = dict(pairs)
    their_hash = got.pop("hash", "")
    if not their_hash:
        return None
    check = "\n".join("%s=%s" % (k, got[k]) for k in sorted(got))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    mine = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mine, their_hash):
        return None
    try:
        if time.time() - int(got.get("auth_date", 0)) > MAX_AGE:
            return None
    except ValueError:
        return None
    try:
        return json.loads(got.get("user", "{}"))
    except ValueError:
        return None


def setting_of(name, key):
    """Значення з таблиці settings бази клієнта. Туди пише бот."""
    path = os.path.join(CLIENTS, name, "zayavky.db")
    if not os.path.isfile(path):
        return ""
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=5)
        try:
            row = conn.execute("SELECT value FROM settings WHERE key=?",
                               (key,)).fetchone()
        finally:
            conn.close()
        return row[0] if row and row[0] else ""
    except Exception:
        return ""


def group_of(name):
    """Чат робочої групи цього клієнта, якщо її підключили."""
    try:
        return int(setting_of(name, "group_id") or 0)
    except ValueError:
        return 0


_member_cache = {}
MEMBER_TTL = 300


def in_group(token, group_id, user_id):
    """Чи є людина в робочій групі.

    Питаємо в Telegram, а не віримо на слово: список учасників групи
    змінюється щодня, і тримати його копію в конфігу означало б, що
    звільнений майстер бачить розклад ще тиждень.
    """
    if not group_id or not user_id:
        return False
    key = (group_id, user_id)
    hit = _member_cache.get(key)
    if hit and time.time() - hit[1] < MEMBER_TTL:
        return hit[0]
    url = ("https://api.telegram.org/bot%s/getChatMember?chat_id=%d&user_id=%d"
           % (token, group_id, user_id))
    ok = False
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))
        status = ((data.get("result") or {}).get("status") or "")
        ok = status in ("creator", "administrator", "member", "restricted")
    except Exception:
        # Не змогли спитати — краще відмовити, ніж пустити зайвого.
        ok = False
    _member_cache[key] = (ok, time.time())
    return ok


def may_see(cfg, name, user_id):
    """Власник бота — завжди. Решта — лише якщо вони в робочій групі."""
    if user_id in (cfg.get("admin_ids") or []):
        return True
    return in_group(cfg.get("token"), group_of(name), user_id)


def rows_for(name, since, until):
    path = os.path.join(CLIENTS, name, "zayavky.db")
    if not os.path.isfile(path):
        return []
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.execute(
            "SELECT id, slot, name, phone, service, master_id, master_name,"
            " price, minutes, deposit, paid, status, username, comment"
            " FROM bookings WHERE slot >= ? AND slot < ? ORDER BY slot",
            (since, until))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def service_list(cfg):
    """Послуги з тривалістю й ціною — для форми додавання запису."""
    out = []
    for sv in cfg.get("services", []):
        who = [m["id"] for m in (cfg.get("masters") or [])
               if sv["id"] in (m.get("services") or {})]
        by = {}
        for m in (cfg.get("masters") or []):
            p = (m.get("services") or {}).get(sv["id"])
            if p:
                by[m["id"]] = str(p)
        out.append({"id": sv["id"], "name": sv.get("name", ""),
                    "minutes": int(sv.get("duration")
                                   or slots.step_minutes(cfg)),
                    "price": str(sv.get("price", "")),
                    "by": by, "masters": who})
    return out


def money_digits(text):
    """Число з ціни: «1 200 ₴» -> 1200. Нема цифр — нуль."""
    d = re.sub(r"[^\d]", "", str(text or ""))
    return int(d) if d else 0


def price_for(cfg, sid, mid):
    """Ціна майстра, якщо в нього своя, інакше базова з послуги."""
    m = slots.master_by_id(cfg, mid) if mid else None
    if m:
        p = (m.get("services") or {}).get(sid)
        if p:
            return str(p)
    sv = slots.service_by_id(cfg, sid)
    return str(sv.get("price", "")) if sv else ""


def add_booking(name, row):
    """Записати в базу клієнта. Повертає номер запису."""
    path = os.path.join(CLIENTS, name, "zayavky.db")
    conn = sqlite3.connect(path, timeout=15)
    try:
        have = {r[1] for r in conn.execute("PRAGMA table_info(bookings)")}
        row = {k: v for k, v in row.items() if k in have}
        keys = list(row)
        cur = conn.execute(
            "INSERT INTO bookings(%s) VALUES(%s)"
            % (",".join(keys), ",".join("?" * len(keys))),
            [row[k] for k in keys])
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def masters_of(cfg):
    out = []
    for m in cfg.get("masters") or []:
        out.append({"id": m.get("id"), "name": m.get("name"),
                    "role": m.get("role", "")})
    return out


def tz_of(cfg):
    if ZoneInfo is None:
        return None
    try:
        return ZoneInfo(cfg.get("timezone", "Europe/Kyiv"))
    except Exception:
        return None


def now_of(cfg):
    z = tz_of(cfg)
    return datetime.now(z) if z else datetime.now()


def busy_by_master(cfg, name, since, until):
    """Зайняті клітинки сітки, окремо для кожного майстра.

    Рахуємо так само, як бот: запис довший за крок сітки забирає
    стільки клітинок, скільки реально триває.
    """
    step = slots.step_minutes(cfg)
    out = {}
    for r in rows_for(name, since, until):
        if r["status"] == "cancelled":
            continue
        try:
            start = datetime.fromisoformat(r["slot"])
        except (TypeError, ValueError):
            continue
        n = max(1, math.ceil((r["minutes"] or step) / step))
        box = out.setdefault(r["master_id"] or "", set())
        for i in range(n):
            box.add((start + timedelta(minutes=step * i)
                     ).isoformat(timespec="minutes"))
    return out


def free_horizon(cfg):
    return int(cfg.get("free_days_ahead", cfg.get("days_ahead", 30)))


def free_day(cfg, day_iso, busy, tzinfo, now_dt):
    """Вільні години цього дня, по майстрах. Порожній список — вихідний."""
    out = []
    for i, m in enumerate(cfg.get("masters") or [None]):
        mid = (m or {}).get("id", "")
        times = slots.free_times(cfg, day_iso, m, None,
                                 busy.get(mid, set()), now_dt, tzinfo)
        if not times:
            continue
        out.append({"id": mid, "i": i if m else "x",
                    "name": (m or {}).get("name", cfg.get("business", "")),
                    "role": (m or {}).get("role", ""),
                    "times": [t[1] for t in times]})
    return out


# ─── Запис із сайту (сторінка закладу на zapys) ────────────────────────
# Сайт не відкривається з Telegram, тож підпису initData тут немає.
# Тому сайт бачить лише те, що бот і так показує будь-кому: послуги,
# ціни, вільні години. Чужих імен і телефонів немає ніде.
# Запис із сайту лягає в ту саму базу з announced=0 — бот сам повідомить
# групу (announce_tick), а клієнт отримає посилання, щоб прив'язати запис
# до свого Telegram і отримувати нагадування.
# Вмикається для закладу окремо: його ім'я має бути в site.json.
SITE_FILE = os.path.join(HERE, "site.json")
SITE_HITS = {}                   # ip -> [час спроб запису]
SITE_MAX = 5                     # записів з однієї адреси
SITE_WINDOW = 15 * 60            # за 15 хвилин


def site_conf():
    try:
        with open(SITE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def site_enabled(name):
    return name in (site_conf().get("clients") or [])


def site_origin_ok(origin):
    allow = site_conf().get("origins") or ["*"]
    return "*" in allow or (origin or "") in allow


def site_rate_ok(ip):
    now = time.time()
    hits = [t for t in SITE_HITS.get(ip, []) if now - t < SITE_WINDOW]
    if len(hits) >= SITE_MAX:
        SITE_HITS[ip] = hits
        return False
    hits.append(now)
    SITE_HITS[ip] = hits
    return True


def site_phone(text):
    """Український мобільний: +380 і 9 цифр. Повертає +380XXXXXXXXX або ''."""
    d = re.sub(r"[^\d]", "", str(text or ""))
    if d.startswith("380") and len(d) == 12:
        return "+" + d
    if d.startswith("0") and len(d) == 10:
        return "+38" + d
    if len(d) == 9:
        return "+380" + d
    return ""


def site_free(cfg, name, day, sid, mid):
    """Вільні години дня під послугу: по одному майстру або по всіх, хто її робить."""
    z, n = tz_of(cfg), now_of(cfg)
    busy = busy_by_master(cfg, name, day + "T00:00", day + "T23:59")
    ms = cfg.get("masters") or []
    if not ms:
        return [{"id": "", "name": cfg.get("business", ""),
                 "times": [t[1] for t in slots.free_times(
                     cfg, day, None, sid, busy.get("", set()), n, z)]}]
    out = []
    for m in ms:
        if mid and m.get("id") != mid:
            continue
        if sid and sid not in (m.get("services") or {}):
            continue
        times = slots.free_times(cfg, day, m, sid,
                                 busy.get(m.get("id") or "", set()), n, z)
        if times:
            out.append({"id": m.get("id"), "name": m.get("name"),
                        "price": price_for(cfg, sid, m.get("id")) if sid else "",
                        "times": [t[1] for t in times]})
    return out



def site_text(html):
    """Текст із розмітки бота: <b>…</b> прибираємо, рядки лишаємо."""
    return re.sub(r"<[^>]+>", "", str(html or "")).strip()


def site_photo_ok(cfg_dir, rel):
    if not rel or not re.match(r"^[A-Za-z0-9_./-]{1,80}$", rel) or ".." in rel:
        return False
    return os.path.isfile(os.path.join(cfg_dir, rel))


def site_info(cfg, name, n, horizon):
    d = os.path.join(CLIENTS, name)
    ms = []
    for m in cfg.get("masters") or []:
        ph = m.get("photo") or ""
        ms.append({"id": m.get("id"), "name": m.get("name"), "role": m.get("role", ""),
                   "about": m.get("about", ""),
                   "workdays": m.get("workdays", cfg.get("workdays", [0, 1, 2, 3, 4])),
                   "from": m.get("work_start", cfg.get("work_start", "09:00")),
                   "to": m.get("work_end", cfg.get("work_end", "19:00")),
                   "photo": ("img/" + ph) if site_photo_ok(d, ph) else ""})
    return {
        "business": cfg.get("business", ""),
        "niche": cfg.get("niche", ""),
        "greeting": site_text(cfg.get("greeting")),
        "contacts": site_text(cfg.get("contacts")),
        "time_note": cfg.get("time_note", ""),
        "lead_min": int(cfg.get("min_lead_minutes") or 0),
        "workdays": cfg.get("workdays", [0, 1, 2, 3, 4]),
        "from": cfg.get("work_start", "09:00"), "to": cfg.get("work_end", "19:00"),
        "cover": "img/cover.jpg" if site_photo_ok(d, "cover.jpg") else "",
        "services": [{k: s[k] for k in ("id", "name", "minutes", "price", "by", "masters")}
                     for s in service_list(cfg)],
        "masters": ms,
        "step": slots.step_minutes(cfg),
        "today": n.strftime("%Y-%m-%d"), "horizon": horizon.isoformat(),
        "bot": setting_of(name, "bot_username")}


def month_bounds(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    start = datetime(y, m, 1)
    end = datetime(y + (m == 12), 1 if m == 12 else m + 1, 1)
    return start.isoformat(timespec="minutes"), end.isoformat(timespec="minutes")


class Handler(BaseHTTPRequestHandler):
    server_version = "rozklad"

    def log_message(self, fmt, *args):
        pass                      # у лог бота це не потрібно

    def reply(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", getattr(self, "_cache", "") or "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for hk, hv in getattr(self, "_hdrs", []):
            self.send_header(hk, hv)
        cors = getattr(self, "_cors", "")
        if cors:
            self.send_header("Access-Control-Allow-Origin", cors)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parts = urllib.parse.urlsplit(self.path)
        bits = [p for p in parts.path.split("/") if p]
        if not bits:
            return self.reply(404, {"error": "not found"})
        name = bits[0]
        cfg = client_cfg(name)
        if not cfg:
            return self.reply(404, {"error": "not found"})

        if len(bits) == 1:
            try:
                with open(PAGE, "rb") as f:
                    return self.reply(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                return self.reply(500, {"error": "page missing"})

        if bits[1] == "site":
            if len(bits) == 2:
                return self.site_page(name)
            if bits[2] == "img":
                return self.site_img(name, cfg, "/".join(bits[3:]))
            if bits[2] == "m" and len(bits) == 4:
                return self.site_media(name, bits[3])
            if bits[2] == "page" and len(bits) == 3:
                if not site_enabled(name):
                    return self.reply(404, {"error": "not found"})
                self.site_cors(name)
                return self.reply(200, {"page": kab.page_public(CLIENTS, name)})
            return self.site_get(name, cfg, bits[2],
                                 urllib.parse.parse_qs(parts.query))
        if bits[1] == "kabinet":
            return self.kab_get(name, cfg, bits[2:],
                                urllib.parse.parse_qs(parts.query))
        if bits[1] != "api":
            return self.reply(404, {"error": "not found"})

        q = urllib.parse.parse_qs(parts.query)
        user = check_init_data((q.get("init") or [""])[0], cfg.get("token"))
        if not user:
            return self.reply(401, {"error": "Відкрийте розклад кнопкою в боті"})
        uid = int(user.get("id") or 0)
        what = bits[2] if len(bits) > 2 else ""

        # Вільні години бачить будь-хто, хто відкрив сторінку з бота:
        # це те саме, що бот і так показує при записі, лише одним екраном.
        if what in ("freemonth", "freeday"):
            z = tz_of(cfg)
            n = now_of(cfg)
            horizon = (n + timedelta(days=free_horizon(cfg))
                       ).date().isoformat()

            if what == "freemonth":
                ym = (q.get("m") or [n.strftime("%Y-%m")])[0]
                if not re.match(r"^\d{4}-\d{2}$", ym):
                    return self.reply(400, {"error": "bad month"})
                a, b = month_bounds(ym)
                busy = busy_by_master(cfg, name, a, b)
                days = {}
                day = datetime.fromisoformat(a).date()
                last = datetime.fromisoformat(b).date()
                while day < last:
                    iso = day.isoformat()
                    if n.date() <= day <= datetime.fromisoformat(
                            horizon).date():
                        free = free_day(cfg, iso, busy, z, n)
                        if free:
                            days[iso] = sum(len(x["times"]) for x in free)
                    day += timedelta(days=1)
                return self.reply(200, {
                    "month": ym, "days": days, "horizon": horizon,
                    "business": cfg.get("business", ""),
                    "bot": setting_of(name, "bot_username"),
                    "masters": masters_of(cfg)})

            d = (q.get("d") or [n.strftime("%Y-%m-%d")])[0]
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
                return self.reply(400, {"error": "bad day"})
            busy = busy_by_master(cfg, name, d + "T00:00", d + "T23:59")
            return self.reply(200, {"day": d,
                                    "free": free_day(cfg, d, busy, z, n),
                                    "bot": setting_of(name, "bot_username"),
                                    "horizon": horizon})

        if not may_see(cfg, name, uid):
            return self.reply(403, {"error": "Розклад видно власнику "
                                             "та учасникам робочої групи"})
        only = None

        if what == "month":
            ym = (q.get("m") or [datetime.now().strftime("%Y-%m")])[0]
            if not re.match(r"^\d{4}-\d{2}$", ym):
                return self.reply(400, {"error": "bad month"})
            a, b = month_bounds(ym)
            rows = [r for r in rows_for(name, a, b) if r["status"] == "new"]
            if only:
                rows = [r for r in rows if r["master_id"] == only]
            days = {}
            for r in rows:
                days[r["slot"][:10]] = days.get(r["slot"][:10], 0) + 1
            return self.reply(200, {"month": ym, "days": days,
                                    "business": cfg.get("business", ""),
                                    "masters": masters_of(cfg), "only": only})

        if what == "list":
            # Усі найближчі записи поспіль, без розбивки по днях.
            n = datetime.now()
            a = n.strftime("%Y-%m-%dT00:00")
            b = (n + timedelta(days=120)).isoformat(timespec="minutes")
            rows = [r for r in rows_for(name, a, b) if r["status"] == "new"]
            if only:
                rows = [r for r in rows if r["master_id"] == only]
            return self.reply(200, {"rows": rows, "masters": masters_of(cfg),
                                    "only": only})

        if what == "form":
            # усе, що потрібно формі додавання: послуги, майстри, крок сітки
            dep = ((cfg.get("payment") or {}).get("deposit") or {})
            return self.reply(200, {"services": service_list(cfg),
                                    "masters": masters_of(cfg),
                                    "step": slots.step_minutes(cfg),
                                    "deposit": {
                                        "type": dep.get("type") or "",
                                        "amount": dep.get("amount") or 0,
                                        "value": dep.get("value") or 0,
                                        "round_to": dep.get("round_to") or 1},
                                    "today": now_of(cfg).strftime("%Y-%m-%d")})

        if what == "freedays":
            # скільки вільних початків кожного дня місяця
            # саме в цього майстра і саме під цю послугу
            ym = (q.get("m") or [now_of(cfg).strftime("%Y-%m")])[0]
            if not re.match(r"^\d{4}-\d{2}$", ym):
                return self.reply(400, {"error": "bad month"})
            sid = (q.get("s") or [""])[0] or None
            mid = (q.get("master") or [""])[0]
            m = slots.master_by_id(cfg, mid) if mid else None
            if mid and m is None:
                return self.reply(400, {"error": "bad master"})
            a, b = month_bounds(ym)
            z, n = tz_of(cfg), now_of(cfg)
            busy = busy_by_master(cfg, name, a, b).get(mid or "", set())
            horizon = (n + timedelta(days=free_horizon(cfg))).date()
            days = {}
            day = datetime.fromisoformat(a).date()
            last = datetime.fromisoformat(b).date()
            while day < last:
                if n.date() <= day <= horizon:
                    free = slots.free_times(cfg, day.isoformat(), m, sid,
                                            busy, n, z)
                    if free:
                        days[day.isoformat()] = len(free)
                day += timedelta(days=1)
            return self.reply(200, {"month": ym, "days": days,
                                    "today": n.strftime("%Y-%m-%d"),
                                    "horizon": horizon.isoformat()})

        if what == "slots":
            # вільні початки для конкретних дня, майстра і послуги
            d = (q.get("d") or [""])[0]
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
                return self.reply(400, {"error": "bad day"})
            sid = (q.get("s") or [""])[0] or None
            mid = (q.get("m") or [""])[0]
            m = slots.master_by_id(cfg, mid) if mid else None
            if mid and m is None:
                return self.reply(400, {"error": "bad master"})
            z = tz_of(cfg)
            busy = busy_by_master(cfg, name, d + "T00:00", d + "T23:59")
            free = slots.free_times(cfg, d, m, sid, busy.get(mid or "", set()),
                                    now_of(cfg), z)
            return self.reply(200, {"day": d, "times": [t[1] for t in free],
                                    "iso": [t[0] for t in free]})

        if what == "day":
            d = (q.get("d") or [datetime.now().strftime("%Y-%m-%d")])[0]
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
                return self.reply(400, {"error": "bad day"})
            rows = rows_for(name, d + "T00:00", d + "T23:59")
            rows = [r for r in rows if r["status"] == "new"]
            if only:
                rows = [r for r in rows if r["master_id"] == only]
            return self.reply(200, {"day": d, "rows": rows,
                                    "masters": masters_of(cfg), "only": only})

        return self.reply(404, {"error": "not found"})

    def do_POST(self):
        """Додавання запису працівником зі сторінки розкладу.

        Пишемо тільки після тих самих перевірок, що й на читання:
        підпис Telegram і право бачити розклад. Годину звіряємо з
        базою ще раз — поки людина заповнювала форму, її могли зайняти.
        """
        parts = urllib.parse.urlsplit(self.path)
        bits = [p for p in parts.path.split("/") if p]
        if len(bits) == 3 and bits[1] == "site" and bits[2] == "book":
            return self.site_book(bits[0])
        if len(bits) >= 3 and bits[1] == "kabinet":
            return self.kab_post(bits[0], bits[2:])
        if len(bits) != 3 or bits[1] != "api" or bits[2] != "add":
            return self.reply(404, {"error": "not found"})
        name = bits[0]
        cfg = client_cfg(name)
        if not cfg:
            return self.reply(404, {"error": "not found"})

        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = 0
        if size <= 0 or size > 64 * 1024:
            return self.reply(400, {"error": "bad body"})
        try:
            body = json.loads(self.rfile.read(size).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self.reply(400, {"error": "bad json"})
        if not isinstance(body, dict):
            return self.reply(400, {"error": "bad json"})

        user = check_init_data(body.get("init") or "", cfg.get("token", ""))
        if not user:
            return self.reply(401, {"error": "bad signature"})
        uid = int(user.get("id") or 0)
        if not may_see(cfg, name, uid):
            return self.reply(403, {"error": "Додавати записи може тільки"
                                             " команда закладу."})

        who = (body.get("name") or "").strip()[:80]
        phone = (body.get("phone") or "").strip()[:30]
        if not who:
            return self.reply(400, {"error": "Вкажіть імʼя клієнта."})
        if len(re.sub(r"[^\d]", "", phone)) < 9:
            return self.reply(400, {"error": "Вкажіть телефон."})

        sid = (body.get("service") or "").strip()
        sv = slots.service_by_id(cfg, sid)
        if not sv:
            return self.reply(400, {"error": "Оберіть послугу."})
        mid = (body.get("master") or "").strip()
        m = slots.master_by_id(cfg, mid) if mid else None
        if (cfg.get("masters") or []) and m is None:
            return self.reply(400, {"error": "Оберіть майстра."})
        if m is not None and sid not in (m.get("services") or {}):
            return self.reply(400, {"error": "Цей майстер не робить цю послугу."})

        day = (body.get("day") or "").strip()
        hhmm = (body.get("time") or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", day) or \
                not re.match(r"^\d{2}:\d{2}$", hhmm):
            return self.reply(400, {"error": "Оберіть дату й час."})

        busy = busy_by_master(cfg, name, day + "T00:00", day + "T23:59")
        free = slots.free_times(cfg, day, m, sid, busy.get(mid or "", set()),
                                now_of(cfg), tz_of(cfg))
        want = [iso for iso, label in free if label == hhmm]
        if not want:
            return self.reply(409, {"error": "Цю годину вже зайняли або вона"
                                             " не підходить під цю послугу."})

        price = (body.get("price") or "").strip()[:40] \
            or price_for(cfg, sid, mid)
        try:
            dep = max(0, int(body.get("deposit") or 0))
        except (TypeError, ValueError):
            dep = 0
        full = money_digits(price)
        if full and dep > full:
            return self.reply(400, {"error": "Передоплата більша за вартість."})

        # Токен, за яким клієнт відкриє свій запис у боті. Інакше його
        # ніяк не сповістити: бот не може написати першим.
        claim = uuid.uuid4().hex[:16]
        un = (body.get("username") or "").strip().lstrip("@")[:40]
        comment = (body.get("comment") or "").strip()[:500]
        n = now_of(cfg)
        bid = add_booking(name, {
            "chat_id": 0, "username": un, "service": sv.get("name", ""),
            "slot": want[0], "name": who, "phone": phone, "comment": comment,
            "status": "new", "created": n.isoformat(timespec="seconds"),
            "master_id": mid, "master_name": (m or {}).get("name", ""),
            "price": price,
            "minutes": int(sv.get("duration") or slots.step_minutes(cfg)),
            "paid": 0, "deposit": dep, "discount": 0,
            "source": (user.get("first_name") or "").strip()
                      or ("@" + user["username"] if user.get("username")
                          else "працівник"),
            "announced": 0, "claim": claim,
        })
        me = setting_of(name, "bot_username")
        return self.reply(200, {
            "ok": True, "id": bid, "slot": want[0], "deposit": dep,
            "link": ("https://t.me/%s?start=p-%s" % (me, claim)) if me else ""})


    # ─── кабінет працівників ───────────────────────────────────────────
    def kab_uid(self, name):
        sid = kab.read_cookie(self.headers.get("Cookie"), name)
        return kab.sess_uid(CLIENTS, name, sid), sid

    def kab_get(self, name, cfg, rest, q):
        W = sys.modules[__name__]
        if not rest:
            tok = (q.get("t") or [""])[0]
            if tok:
                sid = kab.use_login(CLIENTS, name, tok)
                if sid:
                    self._hdrs = [("Set-Cookie", "%s=%s; Path=/%s/kabinet; Max-Age=%d;"
                                   " HttpOnly; Secure; SameSite=Lax"
                                   % (kab.cookie_name(name), sid, name, kab.SESS_TTL))]
                # ключ прибираємо з адреси, щоб не лишився в історії
                self._hdrs = getattr(self, "_hdrs", []) + [
                    ("Location", "/%s/kabinet/%s" % (name, "" if sid else "?e=1"))]
                return self.reply(302, "")
            try:
                with open(os.path.join(HERE, kab.PAGE_FILE), "rb") as f:
                    return self.reply(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                return self.reply(500, {"error": "page missing"})
        if rest[0] == "img":
            return self.site_img_any(name, "/".join(rest[1:]))
        if rest[0] != "api" or len(rest) < 2:
            return self.reply(404, {"error": "not found"})
        uid, _ = self.kab_uid(name)
        if not uid:
            return self.reply(401, {"error": "Увійдіть: напишіть боту /kabinet"})
        what = rest[1]
        if what == "me":
            return self.reply(200, kab.info(cfg, W, name, uid))
        if what == "rows":
            a = (q.get("a") or [""])[0]
            b = (q.get("b") or [""])[0]
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", a) or \
                    not re.match(r"^\d{4}-\d{2}-\d{2}$", b):
                return self.reply(400, {"error": "bad range"})
            return self.reply(200, {"rows": kab.rows(CLIENTS, name, a, b),
                                    "clients": kab.clients_list(CLIENTS, name)})
        if what == "page":
            return self.reply(200, kab.page_state(CLIENTS, name, cfg))
        if what == "media":
            j = media.job((q.get("id") or [""])[0]) if media else None
            return self.reply(200 if j else 404, j or {"error": "not found"})
        if what == "free":
            g = lambda k: (q.get(k) or [""])[0]
            try:
                skip = int(g("skip") or 0) or None
            except ValueError:
                skip = None
            return self.reply(200, {"day": g("d"),
                                    "masters": kab.free(cfg, W, name, g("d"),
                                                        g("s"), g("m"), skip)})
        return self.reply(404, {"error": "not found"})

    def kab_post(self, name, rest):
        cfg = client_cfg(name)
        if not cfg or len(rest) != 2 or rest[0] != "api":
            return self.reply(404, {"error": "not found"})
        origin = self.headers.get("Origin") or ""
        host = self.headers.get("Host") or ""
        if origin and urllib.parse.urlsplit(origin).netloc != host:
            return self.reply(403, {"error": "bad origin"})
        if rest[1] == "media":
            if media is None:
                return self.reply(503, {"error": "На сервері ще немає обробки фото."})
            return self.kab_upload(name, cfg)
        # від чужих сайтів: cookie SameSite=Lax і обовʼязковий JSON
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return self.reply(415, {"error": "json only"})
        uid, sid = self.kab_uid(name)
        if rest[1] == "logout":
            kab.drop_sess(CLIENTS, name, sid)
            self._hdrs = [("Set-Cookie", "%s=; Path=/%s/kabinet; Max-Age=0; HttpOnly;"
                           " Secure; SameSite=Lax" % (kab.cookie_name(name), name))]
            return self.reply(200, {"ok": True})
        if not uid:
            return self.reply(401, {"error": "Увійдіть: напишіть боту /kabinet"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = 0
        if size <= 0 or size > 64 * 1024:
            return self.reply(400, {"error": "bad body"})
        try:
            body = json.loads(self.rfile.read(size).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self.reply(400, {"error": "bad json"})
        if not isinstance(body, dict):
            return self.reply(400, {"error": "bad json"})
        by = str(body.get("by") or "").strip()[:40] or "працівник"
        W = sys.modules[__name__]
        if rest[1] == "page":
            try:
                return self.reply(200, kab.page_save(CLIENTS, name, cfg, body.get("draft")))
            except ValueError as e:
                return self.reply(400, {"error": str(e)})
        if rest[1] == "publish":
            return self.reply(200, kab.page_publish(CLIENTS, name, cfg, by))
        if rest[1] == "undo":
            return self.reply(200, kab.page_undo(CLIENTS, name, cfg))
        fn = {"add": kab.do_add, "cancel": kab.do_cancel, "move": kab.do_move,
              "note": kab.do_note, "client": kab.do_client}.get(rest[1])
        if not fn:
            return self.reply(404, {"error": "not found"})
        code, out = fn(cfg, W, name, body, by)
        return self.reply(code, out)

    def kab_upload(self, name, cfg):
        uid, _ = self.kab_uid(name)
        if not uid:
            return self.reply(401, {"error": "Увійдіть: напишіть боту /kabinet"})
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        kind = (urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("kind") or [""])[0]
        if kind not in media.KINDS:
            return self.reply(400, {"error": "bad kind"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = 0
        video = ctype.startswith("video/")
        if not (video or ctype.startswith("image/")):
            return self.reply(415, {"error": "Підходять фото (JPG, PNG, WEBP) або відео (MP4, MOV)."})
        if video and kind != "work":
            return self.reply(400, {"error": "Відео можна додати лише в роботи майстра."})
        path = None
        try:
            path = media.receive(self.rfile, size, media.VIDEO_MAX if video else media.PHOTO_MAX)
            out = media.start_video(CLIENTS, name, path) if video else media.save_photo(CLIENTS, name, path, kind)
            return self.reply(200, out)
        except ValueError as e:
            return self.reply(400, {"error": str(e)})
        finally:
            if path and os.path.exists(path):
                os.remove(path)

    def site_media(self, name, fn):
        """Фото й відео сторінки: імʼя унікальне, тож кешуємо надовго; відео — частинами (Range)."""
        if not kab.MEDIA_FN.match(fn or ""):
            return self.reply(404, {"error": "not found"})
        path = os.path.join(CLIENTS, name, "media", fn)
        if not os.path.isfile(path):
            return self.reply(404, {"error": "not found"})
        ct = "video/mp4" if fn.endswith(".mp4") else "image/webp"
        total = os.path.getsize(path)
        self._cache = "public, max-age=31536000, immutable"
        rng = re.match(r"^bytes=(\d*)-(\d*)$", self.headers.get("Range") or "")
        if fn.endswith(".mp4") and rng and (rng.group(1) or rng.group(2)):
            a = int(rng.group(1)) if rng.group(1) else max(0, total - int(rng.group(2)))
            b = int(rng.group(2)) if rng.group(1) and rng.group(2) else total - 1
            b = min(b, total - 1, a + 4 * 1024 * 1024 - 1)
            if a > b:
                self._hdrs = [("Content-Range", "bytes */%d" % total)]
                return self.reply(416, b"", ct)
            with open(path, "rb") as f:
                f.seek(a)
                data = f.read(b - a + 1)
            self._hdrs = [("Content-Range", "bytes %d-%d/%d" % (a, b, total)), ("Accept-Ranges", "bytes")]
            return self.reply(206, data, ct)
        with open(path, "rb") as f:
            data = f.read()
        if fn.endswith(".mp4"):
            self._hdrs = [("Accept-Ranges", "bytes")]
        return self.reply(200, data, ct)

    def site_img_any(self, name, rel):
        d = os.path.join(CLIENTS, name)
        if not site_photo_ok(d, rel) or \
                not rel.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            return self.reply(404, {"error": "not found"})
        ext = rel.lower().rsplit(".", 1)[1]
        ct = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
              "webp": "image/webp"}[ext]
        with open(os.path.join(d, rel), "rb") as f:
            return self.reply(200, f.read(), ct)

    # ─── сайт ──────────────────────────────────────────────────────────
    def site_cors(self, name):
        origin = self.headers.get("Origin") or ""
        if not site_enabled(name) or not site_origin_ok(origin):
            return False
        allow = site_conf().get("origins") or ["*"]
        self._cors = "*" if "*" in allow else origin
        return True

    def do_OPTIONS(self):
        bits = [p for p in urllib.parse.urlsplit(self.path).path.split("/") if p]
        if len(bits) < 2 or bits[1] != "site" or not self.site_cors(bits[0]):
            return self.reply(404, {"error": "not found"})
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", self._cors)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def site_page(self, name):
        if not site_enabled(name):
            return self.reply(404, {"error": "not found"})
        try:
            with open(os.path.join(HERE, "site.html"), "rb") as f:
                return self.reply(200, f.read(), "text/html; charset=utf-8")
        except OSError:
            return self.reply(500, {"error": "page missing"})

    def site_img(self, name, cfg, rel):
        d = os.path.join(CLIENTS, name)
        if not site_enabled(name) or not site_photo_ok(d, rel) \
                or not rel.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            return self.reply(404, {"error": "not found"})
        ext = rel.lower().rsplit(".", 1)[1]
        ctype = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[ext]
        with open(os.path.join(d, rel), "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=3600")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def site_get(self, name, cfg, what, q):
        if not self.site_cors(name):
            return self.reply(404, {"error": "not found"})
        n = now_of(cfg)
        horizon = (n + timedelta(days=free_horizon(cfg))).date()
        if what == "info":
            return self.reply(200, site_info(cfg, name, n, horizon))
        sid = (q.get("s") or [""])[0] or None
        if sid and not slots.service_by_id(cfg, sid):
            return self.reply(400, {"error": "Немає такої послуги."})
        mid = (q.get("m") or [""])[0]
        if mid and not slots.master_by_id(cfg, mid):
            return self.reply(400, {"error": "Немає такого майстра."})
        if what == "free":
            d = (q.get("d") or [""])[0]
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
                return self.reply(400, {"error": "bad day"})
            try:
                dd = datetime.fromisoformat(d).date()
            except ValueError:
                return self.reply(400, {"error": "bad day"})
            if dd < n.date() or dd > horizon:
                return self.reply(200, {"day": d, "free": []})
            return self.reply(200, {"day": d, "free": site_free(cfg, name, d, sid, mid)})
        if what == "days":
            # скільки вільних початків у кожен із найближчих днів
            out = {}
            day = n.date()
            while day <= horizon and len(out) < 62:
                c = sum(len(x["times"]) for x in site_free(cfg, name, day.isoformat(), sid, mid))
                if c:
                    out[day.isoformat()] = c
                day += timedelta(days=1)
            return self.reply(200, {"days": out, "horizon": horizon.isoformat()})
        return self.reply(404, {"error": "not found"})

    def site_book(self, name):
        cfg = client_cfg(name)
        if not cfg or not self.site_cors(name):
            return self.reply(404, {"error": "not found"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = 0
        if size <= 0 or size > 16 * 1024:
            return self.reply(400, {"error": "bad body"})
        try:
            body = json.loads(self.rfile.read(size).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self.reply(400, {"error": "bad json"})
        if not isinstance(body, dict):
            return self.reply(400, {"error": "bad json"})
        if (body.get("website") or "").strip():
            # пастка для роботів: людина це поле не бачить
            return self.reply(200, {"ok": True, "id": 0, "link": ""})
        ip = (self.headers.get("X-Forwarded-For") or self.client_address[0] or "").split(",")[0].strip()
        if not site_rate_ok(ip):
            return self.reply(429, {"error": "Забагато спроб. Спробуйте за 15 хвилин або запишіться в боті."})

        who = (body.get("name") or "").strip()[:80]
        if len(who) < 2:
            return self.reply(400, {"error": "Вкажіть ім'я."})
        phone = site_phone(body.get("phone"))
        if not phone:
            return self.reply(400, {"error": "Перевірте телефон: +380 і 9 цифр."})
        sid = (body.get("service") or "").strip()
        sv = slots.service_by_id(cfg, sid)
        if not sv:
            return self.reply(400, {"error": "Оберіть послугу."})
        day = (body.get("day") or "").strip()
        hhmm = (body.get("time") or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", day) or not re.match(r"^\d{2}:\d{2}$", hhmm):
            return self.reply(400, {"error": "Оберіть дату й час."})
        mid = (body.get("master") or "").strip()
        if mid and not slots.master_by_id(cfg, mid):
            return self.reply(400, {"error": "Оберіть майстра."})
        # без майстра — перший вільний, хто робить цю послугу в цей час
        free = site_free(cfg, name, day, sid, mid)
        pick = None
        for x in free:
            if hhmm in x["times"]:
                pick = x
                break
        if not pick:
            return self.reply(409, {"error": "Цю годину щойно зайняли. Оберіть іншу."})
        mid = pick["id"] or ""
        m = slots.master_by_id(cfg, mid) if mid else None
        busy = busy_by_master(cfg, name, day + "T00:00", day + "T23:59")
        fr = slots.free_times(cfg, day, m, sid, busy.get(mid, set()), now_of(cfg), tz_of(cfg))
        want = [iso for iso, label in fr if label == hhmm]
        if not want:
            return self.reply(409, {"error": "Цю годину щойно зайняли. Оберіть іншу."})
        # клієнт уже є в базі — імʼя беремо звідти, щоб скрізь було однакове
        kc = kab.rw(CLIENTS, name)
        try:
            who = kab.client_touch(kc, who, phone, source="site") or who
            kc.commit()
        finally:
            kc.close()
        claim = uuid.uuid4().hex[:16]
        comment = (body.get("comment") or "").strip()[:500]
        bid = add_booking(name, {
            "chat_id": 0, "username": "", "service": sv.get("name", ""),
            "slot": want[0], "name": who, "phone": phone, "comment": comment,
            "status": "new", "created": now_of(cfg).isoformat(timespec="seconds"),
            "master_id": mid, "master_name": (m or {}).get("name", ""),
            "price": price_for(cfg, sid, mid),
            "minutes": int(sv.get("duration") or slots.step_minutes(cfg)),
            "paid": 0, "deposit": 0, "discount": 0,
            "source": "сайт", "announced": 0, "claim": claim,
        })
        me = setting_of(name, "bot_username")
        return self.reply(200, {
            "ok": True, "id": bid, "slot": want[0],
            "master": (m or {}).get("name", ""), "price": price_for(cfg, sid, mid),
            "link": ("https://t.me/%s?start=p-%s" % (me, claim)) if me else ""})


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    cert = os.path.join(HERE, "cert", "fullchain.pem")
    key = os.path.join(HERE, "cert", "privkey.pem")
    if os.path.isfile(cert) and os.path.isfile(key):
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        print("Розклад на https://0.0.0.0:%d" % PORT, flush=True)
    else:
        print("Розклад на http://0.0.0.0:%d (без сертифіката — "
              "Telegram таку адресу не відкриє)" % PORT, flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
