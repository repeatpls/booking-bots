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
import html
import json
import uuid
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import slots                     # ті самі правила розкладу, що й у боті
import kab                       # кабінет працівників на сайті
import mailer                    # листи працівникам
import staff                     # працівники, ролі, вхід за поштою
import stat_kab                  # статистика
import gcal                      # Google Календар
import tgbot                     # бот закладу: ключ, стан, заміна
import zone                      # пауза запису, вивантаження, передача й видалення закладу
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
            cfg = json.load(f)
        cfg["token"] = tgbot.token(CLIENTS, name, cfg)
        cfg["_db"] = os.path.join(CLIENTS, name, "zayavky.db")   # графік майстрів із «Моє портфоліо»
        box = slots._saved(cfg["_db"])       # «Майстри і послуги» та правила запису з кабінету
        cfg.update(slots.team_over(cfg.get("services"), cfg.get("masters"), box.get("team")))
        cfg.update(slots.rules_over(cfg, box.get("rules")))
        return cfg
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
                    "minutes": slots.duration_of(cfg, sv["id"]),
                    "price": str(sv.get("price", "")),
                    "mins": {m["id"]: slots.duration_of(cfg, sv["id"], m) for m in (cfg.get("masters") or [])
                             if sv["id"] in (m.get("services") or {})},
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
    """Зайнятий час кожного майстра, порахований так само, як у бота."""
    return slots.busy_of([r for r in rows_for(name, since, until) if r["status"] != "cancelled"], cfg)


def free_horizon(cfg):
    return int(cfg.get("free_days_ahead", cfg.get("days_ahead", 30)))


def free_day(cfg, day_iso, busy, tzinfo, now_dt):
    """Вільні години цього дня, по майстрах. Порожній список — вихідний."""
    out = []
    for i, m in enumerate(cfg.get("masters") or [None]):
        if slots.hidden(cfg, m):
            continue
        mid = (m or {}).get("id", "")
        times = slots.free_times(cfg, day_iso, m, None,
                                 busy.get(mid), now_dt, tzinfo)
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


GONE = ('<!doctype html><html lang="uk"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Сторінку не знайдено</title><body style="margin:0;min-height:100vh;display:grid;place-content:center;text-align:center;'
        'font:16px/1.5 system-ui,sans-serif;background:#F4F1EA;color:#1C2621;padding:20px"><h1 style="margin:0 0 8px;font-size:24px">'
        'Сторінку не знайдено</h1><div>Перевірте адресу або запитайте у закладу нове посилання.</div></body></html>')


def is_demo(name):
    """Демо-заклади: їхній власник може перемикати кабінет між власником, адміністратором і майстром (site.json → demo)."""
    return name in (site_conf().get("demo") or ("lezo", "kontur"))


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


def site_free(cfg, name, day, sid, mid, busy=None):
    """Вільні години дня по майстрах. Без послуги — одразу для кожної тривалості (by),
    щоб сторінка перемикала послуги без нових запитів."""
    z, n = tz_of(cfg), now_of(cfg)
    if busy is None:
        busy = busy_by_master(cfg, name, day + "T00:00", day + "T23:59")
    ms = cfg.get("masters") or []
    if not ms and cfg.get("_off"):
        return []
    out = []
    for m in ms or [None]:
        i = (m or {}).get("id") or ""
        if m and ((mid and i != mid) or slots.hidden(cfg, m)):
            continue
        does = [s["id"] for s in cfg.get("services") or [] if not m or s["id"] in (m.get("services") or {})]
        if m and sid and sid not in does:
            continue
        ds = {slots.duration_of(cfg, s, m) for s in ([sid] if sid else does)} or {slots.default_minutes(cfg)}
        by = {d: [t[1] for t in slots.free_times(cfg, day, m, sid, busy.get(i), n, z, dur=d)] for d in sorted(ds)}
        times = by[min(by)]
        if times or not m:
            x = {"id": i, "name": m.get("name") if m else cfg.get("business", ""), "times": times}
            if m:
                x["price"] = price_for(cfg, sid, i) if sid else ""
            if not sid:
                x["by"] = by
            out.append(x)
    return out


def site_pay(cfg):
    """Умови передоплати для сторінки — без реквізитів: їх клієнт бачить лише після запису."""
    p = slots.pay_rules(cfg)
    return {"pre": p["pre"] if slots.pay_ways(cfg) else "off", "kind": p["kind"], "fix": p["fix"], "pct": p["pct"]}


def pay_state(cfg, r):
    """Стан передоплати для сторінки клієнта: wait — чекаємо, said — натиснув «Я оплатив», paid, gone — запис знято."""
    st = "gone" if r["status"] != "new" else "paid" if r["paid"] else "said" if r["pay_said"] else "wait"
    return {"st": st, "ask": 1 if st == "wait" and r["rec_ask"] else 0, "rec": 1 if r["rec"] else 0, "deposit": r["deposit"] or 0, "till": r["pay_till"] or "",
            "ways": slots.pay_ways(cfg) if st == "wait" else []}


def biz_phone(name):
    """Телефон закладу з опублікованої сторінки — «+380…» або порожньо."""
    try:
        return site_phone((json.loads(setting_of(name, "page_pub") or "{}") or {}).get("phone"))
    except (ValueError, AttributeError):
        return ""


def site_text(html):
    """Текст із розмітки бота: <b>…</b> прибираємо, рядки лишаємо."""
    return re.sub(r"<[^>]+>", "", str(html or "")).strip()


def site_photo_ok(cfg_dir, rel):
    if not rel or not re.match(r"^[A-Za-z0-9_./-]{1,80}$", rel) or ".." in rel:
        return False
    return os.path.isfile(os.path.join(cfg_dir, rel))


def opt_img(d, rel):
    """Фото з папки закладу (майстри, обкладинка, фото дизайну): великі стискаємо до WEBP ≤1600 px один раз і кешуємо."""
    path = os.path.join(d, rel)
    ext = rel.lower().rsplit(".", 1)[1]
    ctype = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}[ext]
    try:
        size = os.path.getsize(path)
        if size > 250 * 1024 and media and media.can_photo():
            st = os.stat(path)
            key = hashlib.sha1(("%s|%d|%d" % (rel, st.st_size, int(st.st_mtime))).encode()).hexdigest()[:16]
            cdir = os.path.join(d, ".imgcache")
            out = os.path.join(cdir, key + ".webp")
            if not os.path.isfile(out):
                from PIL import Image, ImageOps
                os.makedirs(cdir, exist_ok=True)
                im = ImageOps.exif_transpose(Image.open(path))
                alpha = im.mode in ("RGBA", "LA", "P") and ext == "png"
                im = im.convert("RGBA" if alpha else "RGB")
                if im.width > 1600:
                    im = im.resize((1600, max(1, round(im.height * 1600 / im.width))), Image.LANCZOS)
                im.save(out + ".part", "WEBP", quality=80, method=5)
                os.replace(out + ".part", out)
            if os.path.getsize(out) < size:
                path, ctype = out, "image/webp"
    except Exception as e:
        print("opt_img", rel, e)
    with open(path, "rb") as f:
        return f.read(), ctype


FAV_SIZES = (32, 64, 96, 180)


def fav_key(name):
    """Що зараз у шапці сторінки: логотип (id) або буква — для ?v= в адресі іконки."""
    pub = kab.page_public(CLIENTS, name) or {}
    lg = pub.get("logo")
    if isinstance(lg, dict) and (lg.get("src") or {}).get("s"):
        return "l" + re.sub(r"[^a-f0-9]", "", lg.get("id") or lg["src"]["s"][:16])[:16], pub
    return "t" + re.sub(r"[^A-Fa-f0-9]", "", str(pub.get("acc") or ""))[:6], pub


def fav_png(name, sz=96):
    """Логотип закладу, стиснутий до sz px (кеш на диску); None — логотипа немає."""
    key, pub = fav_key(name)
    if not (key.startswith("l") and media and media.can_photo()):
        return None
    d = os.path.join(CLIENTS, name, "media")
    out = os.path.join(d, "fav-%s-%d.png" % (key[1:], sz))
    try:
        if not os.path.isfile(out):
            from PIL import Image
            im = Image.open(os.path.join(d, pub["logo"]["src"].get("m") or pub["logo"]["src"]["s"])).convert("RGBA")
            im.thumbnail((sz, sz), Image.LANCZOS)
            bg = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
            bg.paste(im, ((sz - im.width) // 2, (sz - im.height) // 2), im)
            bg.save(out + ".part", "PNG", optimize=True)
            os.replace(out + ".part", out)
        with open(out, "rb") as f:
            return f.read()
    except Exception as e:
        print("favicon", name, e)
        return None


def fav_tags(name):
    v, _ = fav_key(name)
    u = "/%s/site/favicon" % name
    return ('<link rel="icon" sizes="64x64" href="%s?s=64&amp;v=%s">'
            '<link rel="apple-touch-icon" href="%s?s=180&amp;v=%s">' % (u, v, u, v)).encode()


def with_fav(page, name, what="Головна сторінка"):
    """Іконка й назва вкладки: «ЛЕЗО - Головна сторінка»."""
    try:
        biz = ((kab.page_public(CLIENTS, name) or {}).get("name") or (client_cfg(name) or {}).get("business") or "").strip()
        if biz:
            page = re.sub(rb"<title>.*?</title>", lambda m: ("<title>%s - %s</title>" % (html.escape(biz), what)).encode("utf-8"),
                          page, count=1, flags=re.S)
        return page.replace(b"</head>", fav_tags(name) + b"</head>", 1)
    except Exception:
        return page


def biz_card(name, cfg):
    """Назва й підпис закладу для листів і сторінки входу."""
    pub = kab.page_public(CLIENTS, name) or {}
    place = ", ".join(x for x in ((pub.get("sub") or "").strip(), (pub.get("city") or "").strip()) if x)
    return {"id": name, "name": (pub.get("name") or cfg.get("business") or name).strip(), "place": place,
            "logo": "/%s/site/favicon?s=96&v=%s" % (name, fav_key(name)[0])}


TH_ACC = {"lis": "#C8A24A", "vuh": "#E6B422", "nich": "#6E9BFF", "tern": "#B07CF0", "vyno": "#E0685C", "smar": "#35C98B",
          "papir": "#2F6F4E", "moloko": "#1A1A1A", "pisok": "#C2703A", "nebo": "#1F6FB2", "myata": "#11795A", "kvit": "#C2185B"}


def mail_look(name):
    """Кнопка в листі — кольору й форми кнопок головної сторінки: (фон, текст, заокруглення)."""
    pub = kab.page_public(CLIENTS, name) or {}
    acc = pub.get("acc") if re.match(r"^#[0-9A-Fa-f]{6}$", str(pub.get("acc") or "")) else TH_ACC.get(pub.get("th"), "#1E3D31")
    lum = sum(k * ((c / 12.92) if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
              for k, c in zip((0.2126, 0.7152, 0.0722), (int(acc[i:i + 2], 16) / 255 for i in (1, 3, 5))))
    rad = pub.get("rad") if isinstance(pub.get("rad"), int) else 2
    return acc, "#FFFFFF" if 1.05 / (lum + 0.05) >= (lum + 0.05) / 0.0545 else "#14100A", min(24, rad)


def public_base(cfg):
    """https-адреса сервера для листів — з налаштувань, а не із запиту."""
    p = urllib.parse.urlsplit((cfg.get("miniapp_url") or "").strip())
    return "https://" + p.netloc if p.scheme == "https" and p.netloc else ""


def site_info(cfg, name, n, horizon):
    d = os.path.join(CLIENTS, name)
    ms = []
    port = kab.port_public(CLIENTS, name) or {}
    revs = kab.reviews(CLIENTS, name)
    for m in cfg.get("masters") or []:
        if slots.hidden(cfg, m):
            continue
        ph = m.get("photo") or ""
        po = (port.get("prof") or {}).get(m.get("name") or "") or {}
        ava = ((po.get("ava") or {}).get("src") or {})
        if ava.get("m") or ava.get("s"):
            ph_url = "m/" + (ava.get("m") or ava.get("s"))
        else:
            ph_url = ("img/" + ph) if site_photo_ok(d, ph) else ""
        ms.append({"id": m.get("id"), "name": m.get("name"), "role": po.get("spec") or m.get("role", ""),
                   "about": po.get("bio") or m.get("about", ""),
                   "disp": po.get("disp", ""), "years": po.get("exp", ""), "cuts": po.get("cuts", ""),
                   "works": po.get("works") or [],
                   "sched": (port.get("mh") or {}).get(m.get("name") or ""),
                   "workdays": slots.schedule_of(cfg, m)[0],
                   "from": slots.schedule_of(cfg, m)[1],
                   "to": slots.schedule_of(cfg, m)[2],
                   "photo": ph_url, "rev": revs.get(m.get("id") or "")})
    return {
        "business": cfg.get("business", ""),
        "niche": cfg.get("niche", ""),
        "greeting": site_text(cfg.get("greeting")),
        "contacts": site_text(cfg.get("contacts")),
        "time_note": cfg.get("time_note", ""),
        "lead_min": slots.lead_minutes(cfg), "cancel_h": slots.cancel_hours(cfg),
        "hours": slots.rules_now(cfg)["days"], "loy": slots.loy_rules(cfg),
        "pay": site_pay(cfg), "cur": slots.biz_rules(cfg)["cur"], "stop": 1 if slots.zone(cfg).get("stop") else 0, "rem": slots.rem_rules(cfg),
        "workdays": cfg.get("workdays", [0, 1, 2, 3, 4]),
        "from": cfg.get("work_start", "09:00"), "to": cfg.get("work_end", "19:00"),
        "cover": "img/cover.jpg" if site_photo_ok(d, "cover.jpg") else "",
        "services": [{k: s[k] for k in ("id", "name", "minutes", "mins", "price", "by", "masters")}
                     for s in service_list(dict(cfg, masters=[m for m in cfg.get("masters") or []
                                                              if not slots.hidden(cfg, m)]))],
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
        if name == "vkhid" and len(bits) == 1:
            return self.login_page()
        cfg = client_cfg(name)
        if not cfg:
            return self.reply(404, {"error": "not found"})

        if len(bits) == 1:
            try:
                with open(PAGE, "rb") as f:
                    return self.reply(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                return self.reply(500, {"error": "page missing"})

        if bits[1] in ("site", "api") and slots.zone(cfg).get("kill"):
            return self.reply(404, GONE, "text/html; charset=utf-8") if len(bits) == 2 else self.reply(404, {"error": "not found"})
        if bits[1] == "site":
            if len(bits) == 2:
                return self.site_page(name)
            if bits[2] == "img":
                return self.site_img(name, cfg, "/".join(bits[3:]))
            if bits[2] == "m" and len(bits) == 4:
                return self.site_media(name, bits[3])
            if bits[2] == "favicon" and len(bits) == 3:
                return self.site_favicon(name, cfg, urllib.parse.parse_qs(parts.query))
            if bits[2] == "page" and len(bits) == 3:
                if not site_enabled(name):
                    return self.reply(404, {"error": "not found"})
                self.site_cors(name)
                return self.reply(200, {"page": kab.page_public(CLIENTS, name)})
            return self.site_get(name, cfg, bits[2],
                                 urllib.parse.parse_qs(parts.query))
        if bits[1:] == ["vkhid"]:
            return self.login_page(name)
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
            busy = busy_by_master(cfg, name, a, b).get(mid or "")
            horizon = (n + timedelta(days=free_horizon(cfg))).date()
            days = {}
            day = datetime.fromisoformat(a).date()
            last = datetime.fromisoformat(b).date()
            while day < last:
                if n.date() <= day <= horizon:
                    free = slots.free_times(cfg, day.isoformat(), m, sid,
                                            busy, n, z, lead=0)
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
            free = slots.free_times(cfg, d, m, sid, busy.get(mid or ""),
                                    now_of(cfg), z, lead=0)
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
        if len(bits) == 3 and bits[1] == "site" and bits[2] == "tg":
            return self.site_tg(bits[0])
        if len(bits) == 3 and bits[1] == "site" and bits[2] == "rec":
            return self.site_rec(bits[0])
        if len(bits) == 3 and bits[1] == "site" and bits[2] == "paid":
            return self.site_paid(bits[0])
        if len(bits) >= 3 and bits[1] == "kabinet":
            return self.kab_post(bits[0], bits[2:])
        if len(bits) == 3 and bits[:2] == ["vkhid", "api"]:
            return self.login_post(bits[2])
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
        if (cfg.get("masters") or cfg.get("_off")) and m is None:
            return self.reply(400, {"error": "Оберіть майстра."})
        if m is not None and sid not in (m.get("services") or {}):
            return self.reply(400, {"error": "Цей майстер не робить цю послугу."})

        day = (body.get("day") or "").strip()
        hhmm = (body.get("time") or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", day) or \
                not re.match(r"^\d{2}:\d{2}$", hhmm):
            return self.reply(400, {"error": "Оберіть дату й час."})

        busy = busy_by_master(cfg, name, day + "T00:00", day + "T23:59")
        free = slots.free_times(cfg, day, m, sid, busy.get(mid or ""),
                                now_of(cfg), tz_of(cfg), lead=0)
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
            "minutes": slots.duration_of(cfg, sid, m),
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
    def kab_me(self, name, cfg):
        """Хто зайшов (роль — щоразу з бази) і ключ сесії."""
        sid = kab.read_cookie(self.headers.get("Cookie"), name)
        return staff.who(CLIENTS, name, cfg, sid), sid

    def kab_cookie(self, name, sid):
        self._hdrs = getattr(self, "_hdrs", []) + [
            ("Set-Cookie", "%s=%s; Path=/%s/kabinet; Max-Age=%d; HttpOnly; Secure; SameSite=Lax"
             % (kab.cookie_name(name), sid, name, kab.SESS_TTL if sid else 0))]

    def kab_info(self, cfg, name, me):
        out = kab.info(cfg, sys.modules[__name__], name, me)
        if is_demo(name) and (me.get("_own") or me["role"] == "owner"):
            out["look"] = me["role"]
        out["gc"] = gcal.state(CLIENTS, name, cfg, me)
        pub = kab.page_public(CLIENTS, name) or {}
        out["skin"], out["skin0"] = staff.look(CLIENTS, name, cfg, me), {k: pub.get(k) for k in ("th", "acc", "rad", "fnt")}
        if me["role"] != "master":
            out["tg"] = tgbot.state(CLIENTS, name, cfg, me, now_of(cfg))
            conn = kab.rw(CLIENTS, name)
            try:
                out["staff"] = staff.people(conn, cfg, now_of(cfg), me["id"])
                out["zone"] = zone.state(conn, cfg, me, now_of(cfg))
                out["zone"]["biz"] = biz_card(name, cfg)["name"]
            finally:
                conn.close()
        return out

    def same_origin(self):
        origin = self.headers.get("Origin") or ""
        return not origin or urllib.parse.urlsplit(origin).netloc == (self.headers.get("Host") or "")

    def json_body(self, most):
        """Тіло запиту як dict; None — відповідь про помилку вже надіслано."""
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            self.reply(415, {"error": "json only"})
            return None
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = 0
        if size <= 0 or size > most:
            self.reply(400, {"error": "bad body"})
            return None
        try:
            body = json.loads(self.rfile.read(size).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            body = None
        if not isinstance(body, dict):
            self.reply(400, {"error": "bad json"})
            return None
        return body

    # ─── вхід за поштою: /vkhid — одна сторінка для всіх закладів ───────
    def login_page(self, name=""):
        try:
            with open(os.path.join(HERE, "vkhid.html"), "rb") as f:
                page = f.read()
        except OSError:
            return self.reply(500, {"error": "page missing"})
        self._hdrs = [("Referrer-Policy", "no-referrer"), ("X-Frame-Options", "DENY")]
        if name:                                        # назва, логотип і вигляд — як на головній сторінці закладу
            pub = kab.page_public(CLIENTS, name) or {}
            biz = dict(biz_card(name, client_cfg(name)), bot=setting_of(name, "bot_username") or "",
                       look={k: pub.get(k) for k in ("th", "acc", "rad", "fnt")})
            page = page.replace(b"/*BIZ*/null", json.dumps(biz, ensure_ascii=False).replace("<", "\\u003c").encode("utf-8"), 1)
            page = with_fav(page, name, "Вхід")
        return self.reply(200, page, "text/html; charset=utf-8")

    def login_post(self, what):
        if not self.same_origin():
            return self.reply(403, {"error": "bad origin"})
        body = self.json_body(4096)
        if body is None:
            return
        ip = self.client_address[0] or ""
        try:
            if what == "code":
                staff.code_start(HERE, CLIENTS, body.get("mail"), ip, client_cfg)
                return self.reply(200, {"ok": True})
            if what == "enter":
                got = staff.code_check(HERE, CLIENTS, body.get("mail"), body.get("code"), ip, client_cfg)
                return self.reply(200, {"list": [dict(biz_card(n, c), role=staff.role_name(p),
                                                      url="/%s/kabinet/?t=%s" % (n, tok)) for n, c, p, tok in got]})
        except staff.No as e:
            return self.reply(400, {"error": str(e)})
        return self.reply(404, {"error": "not found"})

    def staff_post(self, name, cfg, me, sid, body):
        """«Працівники і доступи»: додати, пошта, лист ще раз, роль, видалити."""
        if body.get("do") in ("add", "resend") and not mailer.ready():
            return self.reply(400, {"error": "Пошту для листів ще не підключено на сервері."})
        try:
            out = staff.change(CLIENTS, name, cfg, me, body, now_of(cfg), sid)
        except staff.No as e:
            return self.reply(400, {"error": str(e)})
        msg = out.get("msg") or ""
        base = public_base(cfg) or "https://" + (self.headers.get("Host") or "")
        link = "%s/%s/vkhid?k=%s" % (base, name, out["link"]) if out.get("link") else ""
        if out.get("mail"):
            p, tok = out["mail"]
            card = biz_card(name, cfg)
            sent = staff.mail_quota(HERE) and staff.send_invite(
                p, card["name"], card["place"], tok, base, name, mail_look(name))
            if sent:
                msg = ("Лист надіслано на %s. Він може потрапити в «Спам», тож надійніше надіслати посилання самому." if out.get("added") else
                       "Новий лист надіслано на %s. Попереднє посилання вже не діє.") % p["email"]
            else:
                conn = kab.rw(CLIENTS, name)
                try:
                    conn.execute("UPDATE staff SET inv_at=0 WHERE id=?", (p["id"],))
                    conn.commit()
                finally:
                    conn.close()
                msg = ("Працівника додано, але лист" if out.get("added") else "Лист") + \
                    " не надіслано: пошта не відповіла. Натисніть «Надіслати посилання» ще раз за хвилину."
        cfg = client_cfg(name)
        me, _ = self.kab_me(name, cfg)
        if not me:
            return self.reply(401, {"error": "Увійдіть ще раз."})
        return self.reply(200, dict(self.kab_info(cfg, name, me), msg=msg, rows=out.get("rows") or [], link=link))

    def kab_get(self, name, cfg, rest, q):
        W = sys.modules[__name__]
        if not rest:
            tok = (q.get("t") or [""])[0]
            if tok:
                sid = kab.use_login(CLIENTS, name, tok)
                if sid:
                    self.kab_cookie(name, sid)
                # ключ прибираємо з адреси, щоб не лишився в історії
                self._hdrs = getattr(self, "_hdrs", []) + [
                    ("Location", "/%s/kabinet/" % name if sid else "/%s/vkhid?e=1" % name)]
                return self.reply(302, "")
            try:
                with open(os.path.join(HERE, kab.PAGE_FILE), "rb") as f:
                    return self.reply(200, with_fav(f.read(), name, "Кабінет"), "text/html; charset=utf-8")
            except OSError:
                return self.reply(500, {"error": "page missing"})
        if rest == ["api", "inv"]:                      # сторінка з листа: кого вітаємо
            p = staff.peek(CLIENTS, name, cfg, (q.get("k") or [""])[0])
            return self.reply(200, dict(ok=bool(p), who=p["name"] if p else "", role=staff.role_name(p) if p else ""))
        if rest[0] == "img":
            return self.site_img_any(name, "/".join(rest[1:]))
        if rest[0] != "api" or len(rest) < 2:
            return self.reply(404, {"error": "not found"})
        me, _ = self.kab_me(name, cfg)
        if not me:
            return self.reply(401, {"error": "Увійдіть ще раз."})
        mid = me["id"] if me["role"] == "master" else ""    # майстер бачить лише своє
        what = rest[1]
        if what == "me":
            return self.reply(200, self.kab_info(cfg, name, me))
        if what == "rec":                               # квитанція: лише ті, хто підтверджує оплати
            if mid:
                return self.reply(403, {"error": "Квитанції бачать власник і адміністратор."})
            b = kab.booking(CLIENTS, name, int((q.get("id") or ["0"])[0]) if (q.get("id") or ["0"])[0].isdigit() else 0) or {}
            path = media.rec_path(CLIENTS, name, b.get("rec") or "") if media else ""
            if not path or not os.path.isfile(path):
                return self.reply(404, {"error": "Квитанції немає."})
            pdf = path.endswith(".pdf")
            self._hdrs = getattr(self, "_hdrs", []) + [("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'"),
                                                       ("Content-Disposition", '%s; filename="kvytanciya-%s.%s"' % ("attachment" if pdf else "inline", b["id"], "pdf" if pdf else "jpg"))]
            with open(path, "rb") as f:
                return self.reply(200, f.read(), "application/pdf" if pdf else "image/jpeg")
        if what in ("stat", "statx"):
            if not stat_kab.may(cfg, me):
                return self.reply(403, {"error": "Статистику бачить власник. Доступ можна дати в «Налаштуваннях»."})
            a, b = (q.get("a") or [""])[0], (q.get("b") or [""])[0]
            try:
                if what == "stat":
                    return self.reply(200, stat_kab.screen(CLIENTS, name, cfg, me, a, b, now_of(cfg)))
                out = stat_kab.book(CLIENTS, name, cfg, me, a, b, now_of(cfg))
            except ValueError:
                return self.reply(400, {"error": "Неправильні дати."})
            self._hdrs = getattr(self, "_hdrs", []) + [("Content-Disposition", 'attachment; filename="%s-statystyka-%s-%s.xlsx"' % (name, a, b))]
            return self.reply(200, out, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if what == "dump":
            if me["role"] != "owner":
                return self.reply(403, {"error": "Базу вивантажує лише власник."})
            self._hdrs = getattr(self, "_hdrs", []) + [("Content-Disposition", 'attachment; filename="%s-%s.xlsx"' % (name, now_of(cfg).date()))]
            return self.reply(200, zone.dump(CLIENTS, name, cfg), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if what == "rev":
            return self.reply(200, {"rev": kab.rev(CLIENTS, name)})
        if what == "rows":
            a = (q.get("a") or [""])[0]
            b = (q.get("b") or [""])[0]
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", a) or \
                    not re.match(r"^\d{4}-\d{2}-\d{2}$", b):
                return self.reply(400, {"error": "bad range"})
            v = kab.rev(CLIENTS, name)                       # до читання: пізніша зміна дасть новий відбиток
            return self.reply(200, {"rev": v, "rows": [r for r in kab.rows(CLIENTS, name, a, b)
                                             if not mid or r.get("master_id") == mid],
                                    "clients": kab.clients_list(CLIENTS, name, mid,
                                                                now_of(cfg).isoformat(timespec="minutes"))})
        if what == "page":
            st = kab.page_state(CLIENTS, name, cfg)
            if mid and st["pub"]:                            # майстрові чернетка не потрібна
                st = dict(st, draft=st["pub"], dirty=False)
            return self.reply(200, st)
        if what == "port":
            d = kab.port_get(CLIENTS, name)
            if mid:
                d = {k: {n: v for n, v in (d.get(k) or {}).items() if n == me["name"]}
                     for k in ("prof", "mh", "vis", "sexes")}
            return self.reply(200, d)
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
                                                        g("s"), mid or g("m"), skip)})
        return self.reply(404, {"error": "not found"})

    def kab_post(self, name, rest):
        cfg = client_cfg(name)
        if not cfg or len(rest) != 2 or rest[0] != "api":
            return self.reply(404, {"error": "not found"})
        if not self.same_origin():
            return self.reply(403, {"error": "bad origin"})
        if rest[1] == "media":
            if media is None:
                return self.reply(503, {"error": "На сервері ще немає обробки фото."})
            return self.kab_upload(name, cfg)
        # від чужих сайтів: cookie SameSite=Lax і обовʼязковий JSON
        body = self.json_body(512 * 1024)
        if body is None:
            return
        if rest[1] == "enter":                          # кнопка «Увійти» на сторінці з листа
            sid = staff.enter(CLIENTS, name, cfg, str(body.get("k") or ""))
            if not sid:
                return self.reply(410, {"error": "Посилання вже не діє."})
            self.kab_cookie(name, sid)
            return self.reply(200, {"ok": True})
        me, sid = self.kab_me(name, cfg)
        if rest[1] == "logout":
            kab.drop_sess(CLIENTS, name, sid)
            self.kab_cookie(name, "")
            return self.reply(200, {"ok": True})
        if not me:
            return self.reply(401, {"error": "Увійдіть ще раз."})
        by, mid = me["name"].replace("\u00a0", " ")[:40], me["id"] if me["role"] == "master" else ""
        if rest[1] in ("page", "publish", "undo") and mid:
            return self.reply(403, {"error": "Сторінку закладу змінюють власник і адміністратор."})
        if rest[1] == "staff":
            return self.staff_post(name, cfg, me, sid, body)
        if rest[1] == "as":                             # демо: подивитись очима іншої ролі
            if not is_demo(name) or not (me.get("_own") or me["role"] == "owner"):
                return self.reply(403, {"error": "Немає доступу."})
            staff.look_as(CLIENTS, name, sid, str(body.get("role") or ""))
            return self.reply(200, {"ok": True})
        if rest[1] == "zone":
            base = public_base(cfg) or "https://" + (self.headers.get("Host") or "")
            try:
                out = zone.act(CLIENTS, name, cfg, me, body, now_of(cfg), "%s/%s/kabinet/" % (base, name), biz_card(name, cfg)["name"])
            except staff.No as e:
                return self.reply(400, {"error": str(e)})
            cfg = client_cfg(name)
            return self.reply(200, dict(self.kab_info(cfg, name, dict(me)), msg=out["msg"]))
        if slots.zone(cfg).get("kill"):
            return self.reply(409, {"error": "Заклад видалено. Спершу відновіть його."})
        if rest[1] == "bot":
            base = public_base(cfg) or "https://" + (self.headers.get("Host") or "")
            try:
                got = tgbot.act(CLIENTS, name, cfg, me, body, now_of(cfg), "%s/%s/site/" % (base, name), biz_card(name, cfg)["name"])
            except staff.No as e:
                return self.reply(400, {"error": str(e)})
            cfg = client_cfg(name)
            return self.reply(200, dict(got, tg=tgbot.state(CLIENTS, name, cfg, me, now_of(cfg))))
        if rest[1] == "look":                           # вигляд кабінету — особистий
            try:
                staff.look_save(CLIENTS, name, cfg, me, body.get("look"), set(TH_ACC) | {"tsyr", "auto"})
            except staff.No as e:
                return self.reply(400, {"error": str(e)})
            return self.reply(200, {"ok": True})
        if rest[1] == "gcal":
            try:
                got = gcal.act(CLIENTS, name, cfg, me, body, now_of(cfg))
            except staff.No as e:
                return self.reply(400, {"error": str(e), "gc": gcal.state(CLIENTS, name, cfg, me)})
            return self.reply(200, dict(got, gc=gcal.state(CLIENTS, name, cfg, me)))
        if rest[1] == "ntf":
            try:
                return self.reply(200, staff.ntf(CLIENTS, name, cfg, me, body, setting_of(name, "bot_username")))
            except staff.No as e:
                return self.reply(400, {"error": str(e)})
        if rest[1] == "keep":                           # утримані передоплати — у виручку чи окремо
            if mid or not stat_kab.may(cfg, me):
                return self.reply(403, {"error": "Немає доступу."})
            kab.rules_save(CLIENTS, name, cfg, dict(slots.rules_now(cfg), keep=1 if body.get("on") else 0), True,
                           now_of(cfg).isoformat(timespec="minutes"))
            return self.reply(200, {"ok": True})
        if rest[1] == "rules":
            if mid:
                return self.reply(403, {"error": "Налаштування змінюють власник і адміністратор."})
            if isinstance(body.get("rules"), dict):          # це перемикають на екрані «Статистика»
                body["rules"]["keep"] = slots.rules_now(cfg)["keep"]
            if me["role"] != "owner" and isinstance(body.get("rules"), dict):       # гроші змінює лише власник
                was = slots.rules_now(cfg)
                body["rules"].update(loy=was["loy"], mail=was["mail"], adm=was["adm"])
                if not was["adm"]["pay"]:
                    body["rules"]["pay"] = was["pay"]
            try:
                rows = kab.rules_save(CLIENTS, name, cfg, body.get("rules"), bool(body.get("sure")),
                                      now_of(cfg).isoformat(timespec="minutes"))
            except ValueError as e:
                return self.reply(400, {"error": str(e)})
            if rows:
                return self.reply(409, {"rows": rows[:5], "count": len(rows)})
            return self.reply(200, self.kab_info(client_cfg(name), name, me))
        body["_mid"] = mid
        if mid:                                         # майстер працює лише зі своїми записами й клієнтами
            if rest[1] in ("add", "move"):
                body["master"] = mid
            if rest[1] in ("cancel", "move"):
                try:
                    b = kab.booking(CLIENTS, name, int(body.get("id")))
                except (TypeError, ValueError):
                    b = None
                if not b or b.get("master_id") != mid:
                    return self.reply(403, {"error": "Це запис іншого майстра."})
        W = sys.modules[__name__]
        if rest[1] == "page":
            try:
                return self.reply(200, kab.page_save(CLIENTS, name, cfg, body.get("draft")))
            except ValueError as e:
                return self.reply(400, {"error": str(e)})
        if rest[1] == "team":
            now = now_of(cfg).isoformat(timespec="minutes")
            try:
                kab.team_save(CLIENTS, name, cfg, body.get("team"), mid or "owner", now)
            except kab.Refuse as e:
                return self.reply(409, {"error": str(e), "rows": e.rows[:20], "what": e.what})
            return self.reply(200, self.kab_info(client_cfg(name), name, me))
        if rest[1] == "port":
            d = body.get("port")
            if mid and (not isinstance(d, dict) or any(n != me["name"] for box in d.values() if isinstance(box, dict) for n in box)):
                return self.reply(403, {"error": "Можна змінювати лише своє портфоліо."})
            try:
                kab.port_save(CLIENTS, name, d)
                return self.reply(200, {"ok": True})
            except ValueError as e:
                return self.reply(400, {"error": str(e)})
        if rest[1] == "publish":
            return self.reply(200, kab.page_publish(CLIENTS, name, cfg, by))
        if rest[1] == "undo":
            return self.reply(200, kab.page_undo(CLIENTS, name, cfg))
        if rest[1] == "pay" and mid:
            return self.reply(403, {"error": "Оплати підтверджують власник і адміністратор."})
        if rest[1] == "text" and mid:
            return self.reply(403, {"error": "Тексти відгуків ховають власник і адміністратор."})
        if rest[1] == "price" and mid:
            return self.reply(403, {"error": "Суму змінюють власник і адміністратор."})
        fn = {"pay": kab.do_pay, "price": kab.do_price, "miss": kab.do_miss, "text": kab.do_text, "add": kab.do_add, "cancel": kab.do_cancel, "move": kab.do_move,
              "note": kab.do_note, "client": kab.do_client}.get(rest[1])
        if not fn:
            return self.reply(404, {"error": "not found"})
        code, out = fn(cfg, W, name, body, by)
        return self.reply(code, out)

    def kab_upload(self, name, cfg):
        me, _ = self.kab_me(name, cfg)
        if not me:
            return self.reply(401, {"error": "Увійдіть ще раз."})
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        kind = (urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("kind") or [""])[0]
        if kind not in media.KINDS:
            return self.reply(400, {"error": "bad kind"})
        if kind != "work" and me["role"] == "master":
            return self.reply(403, {"error": "Сторінку закладу змінюють власник і адміністратор."})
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
        data, ct = opt_img(d, rel)
        self._cache = "public, max-age=86400"
        return self.reply(200, data, ct)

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

    def site_favicon(self, name, cfg, q):
        """Іконка вкладки: логотип закладу, стиснутий до 32/64/180 px PNG (кеш на диску), або буква на кольорі акценту."""
        try:
            sz = int((q.get("s") or ["64"])[0])
        except ValueError:
            sz = 64
        sz = sz if sz in FAV_SIZES else 64
        key, pub = fav_key(name)
        self._cache = "public, max-age=31536000, immutable" if q.get("v") else "public, max-age=300"
        png = fav_png(name, sz)
        if png:
            return self.reply(200, png, "image/png")
        acc = pub.get("acc") if re.match(r"^#[0-9A-Fa-f]{6}$", str(pub.get("acc") or "")) else "#1F3D30"
        nm = (pub.get("name") or cfg.get("business") or "?").strip() or "?"
        ch = html.escape(nm[0].upper())
        r, g, b = int(acc[1:3], 16), int(acc[3:5], 16), int(acc[5:7], 16)
        ink = "#111" if (r * 299 + g * 587 + b * 114) / 1000 > 150 else "#fff"
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="%s"/>'
               '<text x="32" y="44" font-family="Arial,Helvetica,sans-serif" font-size="36" font-weight="700" text-anchor="middle" fill="%s">%s</text></svg>'
               % (acc, ink, ch))
        return self.reply(200, svg.encode("utf-8"), "image/svg+xml")

    def site_page(self, name):
        if not site_enabled(name):
            return self.reply(404, {"error": "not found"})
        try:
            with open(os.path.join(HERE, "site.html"), "rb") as f:
                return self.reply(200, with_fav(f.read(), name), "text/html; charset=utf-8")
        except OSError:
            return self.reply(500, {"error": "page missing"})

    def site_img(self, name, cfg, rel):
        d = os.path.join(CLIENTS, name)
        if not site_enabled(name) or not site_photo_ok(d, rel) \
                or not rel.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            return self.reply(404, {"error": "not found"})
        data, ctype = opt_img(d, rel)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=86400")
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
            horizon = min(horizon, day + timedelta(days=61))
            busy = busy_by_master(cfg, name, day.isoformat(), horizon.isoformat() + "T23:59")     # один запит на весь період
            while day <= horizon:
                c = sum(len(x["times"]) for x in site_free(cfg, name, day.isoformat(), sid, mid, busy))
                if c:
                    out[day.isoformat()] = c
                day += timedelta(days=1)
            return self.reply(200, {"days": out, "horizon": horizon.isoformat()})
        return self.reply(404, {"error": "not found"})

    def site_book(self, name):
        cfg = client_cfg(name)
        if not cfg or slots.zone(cfg).get("kill") or not self.site_cors(name):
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
        if day > (now_of(cfg) + timedelta(days=free_horizon(cfg))).date().isoformat():
            return self.reply(400, {"error": "Так далеко наперед запис ще не відкрито."})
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
        fr = slots.free_times(cfg, day, m, sid, busy.get(mid), now_of(cfg), tz_of(cfg))
        want = [iso for iso, label in fr if label == hhmm]
        if not want:
            return self.reply(409, {"error": "Цю годину щойно зайняли. Оберіть іншу."})
        if slots.zone(cfg).get("stop") or slots.zone(cfg).get("kill"):
            tel = biz_phone(name)
            return self.reply(409, {"error": "Запис тимчасово призупинено. Зателефонуйте нам%s." % (": " + tel if tel else "")})
        # клієнт уже є в базі — імʼя беремо звідти, щоб скрізь було однакове
        kc = kab.rw(CLIENTS, name)
        try:
            lim = int(cfg.get("max_active") or 0)
            if lim and kab.active_count(kc, phone, now_of(cfg).isoformat(timespec="minutes")) >= lim:
                tel = biz_phone(name)
                return self.reply(409, {"error": "На цей номер уже є %s. Щоб додати ще один, зателефонуйте нам%s."
                                        % (kab.rec_n(lim), ": " + tel if tel else "")})
            said, who = who, kab.client_touch(kc, who, phone, source="site") or who
            n = now_of(cfg)
            cost = slots.loyal_price(cfg, kc, price_for(cfg, sid, mid), phone, n.isoformat(timespec="minutes"))
            nt = n.isoformat(timespec="minutes")
            missed = slots.missed_of(kc, phone, nt)
            dep = slots.deposit_of(cfg, cost["price"], slots.visits_of(kc, phone, nt), missed)
            key = uuid.uuid4().hex if dep else ""
            till = slots.pay_deadline(n, want[0]) if dep else None
            kc.commit()
        finally:
            kc.close()
        claim = uuid.uuid4().hex[:16]
        comment = kab.name_note(said, who, (body.get("comment") or "").strip()[:500])
        bid = add_booking(name, {
            "chat_id": 0, "username": "", "service": sv.get("name", ""),
            "slot": want[0], "name": who, "phone": phone, "comment": comment,
            "status": "new", "created": now_of(cfg).isoformat(timespec="seconds"),
            "master_id": mid, "master_name": (m or {}).get("name", ""),
            "price": cost["price"], "discount": cost["discount"], "price_full": cost["price_full"],
            "minutes": slots.duration_of(cfg, sid, m),
            "paid": 0, "deposit": dep, "pay_till": till, "pay_key": key,
            "source": "сайт", "announced": 0, "claim": claim,
        })
        me = setting_of(name, "bot_username")
        return self.reply(200, {
            "ok": True, "id": bid, "slot": want[0],
            "master": (m or {}).get("name", ""), "price": cost["price"],
            "discount": cost["discount"], "full": cost["price_full"], "key": key,
            "pay": {"st": "wait", "missed": missed >= slots.MISS_MAX, "deposit": dep, "till": till, "ways": slots.pay_ways(cfg)} if dep else None,
            "link": ("https://t.me/%s?start=p-%s" % (me, claim)) if me else ""})


    def site_tg(self, name):
        """Сторінка після запису чекає, чи натиснув клієнт «Почати»: бот прибирає одноразовий код запису."""
        if not client_cfg(name) or not self.site_cors(name):
            return self.reply(404, {"error": "not found"})
        body = self.json_body(512)
        if body is None:
            return
        code = str(body.get("c") or "")
        if not re.match(r"^[0-9a-f]{16}$", code):
            return self.reply(400, {"error": "bad code"})
        conn = kab.rw(CLIENTS, name)
        try:
            wait = conn.execute("SELECT 1 FROM bookings WHERE claim=?", (code,)).fetchone()
        finally:
            conn.close()
        return self.reply(200, {"on": not wait})

    def site_rec(self, name):
        """Клієнт надсилає квитанцію зі сторінки: тіло запиту — сам файл, ключ запису — в адресі."""
        cfg = client_cfg(name)
        if not cfg or media is None or slots.zone(cfg).get("kill") or not self.site_cors(name):
            return self.reply(404, {"error": "not found"})
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        try:
            bid, size = int((q.get("id") or ["0"])[0]), int(self.headers.get("Content-Length") or 0)
        except ValueError:
            bid, size = 0, 0
        key, path = (q.get("key") or [""])[0], None

        def booking():
            conn = kab.rw(CLIENTS, name)
            try:
                r = conn.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
            finally:
                conn.close()
            return r if r and r["pay_key"] and hmac.compare_digest(r["pay_key"].encode(), key.encode()) else None
        r = booking()                                 # ключ — до прийому файлу
        if not r:
            self.close_connection = True
            return self.reply(404, {"error": "Немає такого запису."})
        if r["status"] != "new" or r["paid"]:
            self.close_connection = True
            return self.reply(200, pay_state(cfg, r))
        try:
            path = media.receive(self.rfile, size, media.REC_MAX)
            fn = media.save_receipt(CLIENTS, name, path)
        except ValueError as e:
            self.close_connection = True
            return self.reply(400, {"error": str(e)})
        finally:
            if path and os.path.exists(path):
                os.remove(path)
        conn = kab.rw(CLIENTS, name)
        try:
            if kab.take_receipt(conn, bid, fn, now_of(cfg).isoformat(timespec="seconds")):
                kab.event(conn, bid, "rec", r["slot"], "клієнт")
                old = r["rec"]
            else:
                old = fn                              # тієї ж миті підтвердили чи зняли — файл не потрібен
            conn.commit()
        finally:
            conn.close()
        if old and os.path.exists(media.rec_path(CLIENTS, name, old) or "-"):
            os.remove(media.rec_path(CLIENTS, name, old))
        return self.reply(200, pay_state(cfg, booking()))

    def site_paid(self, name):
        """Клієнт на сторінці: дізнатись стан передоплати або сказати «Я оплатив» (said)."""
        cfg = client_cfg(name)
        if not cfg or not self.site_cors(name):
            return self.reply(404, {"error": "not found"})
        body = self.json_body(2048)
        if body is None:
            return
        key = str(body.get("key") or "")
        try:
            bid = int(body.get("id"))
        except (TypeError, ValueError):
            bid = 0
        conn = kab.rw(CLIENTS, name)
        try:
            r = conn.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
            if not r or not r["pay_key"] or not hmac.compare_digest(r["pay_key"], key):
                return self.reply(404, {"error": "Немає такого запису."})
            if body.get("said") and r["rec_ask"]:
                return self.reply(409, {"error": "Заклад просить квитанцію. Надішліть файл або скрін."})
            if body.get("said") and conn.execute(
                    "UPDATE bookings SET pay_said=? WHERE id=? AND status='new' AND paid=0 AND pay_said IS NULL",
                    (now_of(cfg).isoformat(timespec="seconds"), bid)).rowcount:
                kab.event(conn, bid, "said", r["slot"], "клієнт")
                conn.commit()
                r = conn.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
            return self.reply(200, pay_state(cfg, r))
        finally:
            conn.close()


def main():
    threading.Thread(target=zone.loop, args=(CLIENTS,), daemon=True).start()
    threading.Thread(target=tgbot.loop, args=(CLIENTS,), daemon=True).start()
    threading.Thread(target=gcal.loop, args=(CLIENTS, client_cfg, now_of), daemon=True).start()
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
