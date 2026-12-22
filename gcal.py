# -*- coding: utf-8 -*-
"""Google Календар: записи майстра (або всього закладу) самі зʼявляються в календарі, а зайнятий там час закриває запис.

Сервіс ходить у Google службовим акаунтом (google.json поруч із web.py). Людина сама ділиться з ним своїм календарем.
Чий це календар, доводить код: подію з ним сервіс кладе в календар, а людина вписує його в кабінеті.
Назв чужих справ у Google навіть не просимо — лише коли вони починаються й закінчуються.
gcal       хто (id майстра або * — весь заклад) → календар
gcal_ev    які записи вже в календарі та відбиток того, що там написано
gcal_busy  зайнятий у календарі час: читає slots.busy_of
"""
import base64
import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import kab
import slots
import staff

HERE = os.path.dirname(os.path.abspath(__file__))
KEY = os.path.join(HERE, "google.json")
API = "https://www.googleapis.com/calendar/v3/calendars/"
CAL = re.compile(r"^[^@\s/]{1,200}@[a-z0-9.-]+\.[a-z]{2,}$")
ALL = "*"
BUSY_EVERY = 60                   # як часто питаємо про зайнятий час
CODE_TTL, CODE_TRIES = 900, 5
_tok, _lock = {}, threading.Lock()
_codes = {}                       # (заклад, хто) → {cal, h, at, tries}
_asked = {}                       # (заклад, хто) → коли людина просила коди
_mark, _next = {}, {}             # стан бази, для якого все вже надіслано; коли наступна спроба


class Err(Exception):
    """code: 0 — немає звʼязку, 404/403 — немає доступу до календаря."""

    def __init__(self, code):
        super().__init__(str(code))
        self.code = code


# ─── доступ до Google ───
def _key():
    try:
        mt = os.stat(KEY).st_mtime_ns
        if _tok.get("mt") != mt:
            with open(KEY, encoding="utf-8") as f:
                k = json.load(f)
            _tok.clear()
            _tok.update(mt=mt, mail=k["client_email"], pem=k["private_key"], uri=k.get("token_uri") or "https://oauth2.googleapis.com/token")
        return _tok
    except (OSError, ValueError, KeyError):
        return None


def mail():
    """Адреса, якій люди відкривають календар; порожньо — на сервері ще немає ключа."""
    k = _key()
    return k["mail"] if k else ""


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=")


def _sign(pem, data):
    """Підпис RS256 засобами openssl: ключ іде через stdin і на диск не потрапляє."""
    with tempfile.NamedTemporaryFile() as f:
        f.write(data)
        f.flush()
        return subprocess.run(["openssl", "dgst", "-sha256", "-sign", "/dev/stdin", f.name], input=pem.encode("utf-8"),
                              capture_output=True, timeout=10, check=True).stdout


def _bearer():
    with _lock:
        k = _key()
        if not k:
            raise Err(0)
        if k.get("till", 0) > time.time() + 60:
            return k["bearer"]
        t = int(time.time())
        head = _b64(b'{"alg":"RS256","typ":"JWT"}') + b"." + _b64(json.dumps(
            {"iss": k["mail"], "scope": "https://www.googleapis.com/auth/calendar.events", "aud": k["uri"], "iat": t, "exp": t + 3600}).encode())
        try:
            jwt = head + b"." + _b64(_sign(k["pem"], head))
            body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": jwt.decode()}).encode()
            with urllib.request.urlopen(urllib.request.Request(k["uri"], data=body), timeout=15) as r:
                d = json.loads(r.read().decode("utf-8"))
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print("gcal: Google не дав доступу:", e, flush=True)
            raise Err(0)
        k["bearer"], k["till"] = d["access_token"], t + int(d.get("expires_in") or 3600)
        return k["bearer"]


def ask(method, cal, path="", body=None, **q):
    url = API + urllib.parse.quote(cal, safe="") + "/events" + ("/" + path if path else "") + ("?" + urllib.parse.urlencode(q) if q else "")
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode("utf-8") if body is not None else None,
                                 headers={"Authorization": "Bearer " + _bearer(), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            t = r.read()
            return json.loads(t.decode("utf-8")) if t else {}
    except urllib.error.HTTPError as e:
        why = e.read().decode("utf-8", "replace")
        if e.code == 429 or (e.code == 403 and "imitExceeded" in why):     # ліміт запитів — це не відмова в доступі
            raise Err(429)
        if e.code == 403 and "accessNotConfigured" in why:
            print("gcal: у проєкті Google не ввімкнено Calendar API", flush=True)
            raise Err(0)
        raise Err(e.code)
    except (OSError, ValueError):
        raise Err(0)


# ─── база ───
def ensure(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS gcal(who TEXT PRIMARY KEY, cal TEXT, busy INTEGER DEFAULT 1, at REAL, err TEXT DEFAULT '', off INTEGER DEFAULT 0)")
    conn.execute("CREATE TABLE IF NOT EXISTS gcal_ev(who TEXT, bid INTEGER, h TEXT, day TEXT, PRIMARY KEY(who, bid))")
    conn.execute("CREATE TABLE IF NOT EXISTS gcal_busy(who TEXT, d TEXT, a INTEGER, b INTEGER)")


def _db(clients, name):
    conn = kab.rw(clients, name)
    ensure(conn)
    return conn


# ─── кабінет ───
def _who(cfg, me, what):
    """Чиє це підключення; None — людині не можна."""
    if what == "all":
        return ALL if me["role"] == "owner" or (me["role"] == "admin" and slots.biz_rules(cfg)["adm"]["int"]) else None
    return me["id"] if any(m.get("id") == me["id"] for m in cfg.get("masters") or []) else None


def state(clients, name, cfg, me):
    out, conn = {"mail": mail()}, _db(clients, name)
    try:
        for what in ("me", "all"):
            who = _who(cfg, me, what)
            if not who:
                continue
            r = conn.execute("SELECT * FROM gcal WHERE who=? AND off=0", (who,)).fetchone()
            c = _codes.get((name, who))
            out[what] = {"cal": r["cal"] if r else "", "busy": r["busy"] if r else 1, "err": r["err"] if r else "",
                         "wait": c["cal"] if c and time.time() - c["at"] < CODE_TTL else ""}
    finally:
        conn.close()
    return out


NOACC = "Немає доступу до цього календаря. Перевірте, що додали нашу адресу й дали право вносити зміни в події, і спробуйте ще раз."


def act(clients, name, cfg, me, d, now):
    """check — чи відкрито календар, і код у ньому; on — код вписано; no — передумали; busy; off."""
    what = "all" if d.get("who") == "all" else "me"
    who, do = _who(cfg, me, what), str(d.get("do") or "")
    if not who:
        raise staff.No("Немає доступу.")
    if do == "state":
        return {}
    k = (name, who)
    if do == "check":
        cal = str(d.get("cal") or "").strip().lower()
        if not CAL.match(cal):
            raise staff.No("Впишіть свою Gmail-адресу повністю, наприклад oleh@gmail.com.")
        if not mail():
            raise staff.No("Підключення календаря ще налаштовується. Спробуйте пізніше.")
        hist = _asked[k] = [t for t in _asked.get(k, []) if time.time() - t < 3600]
        if len(hist) >= 10:
            raise staff.No("Забагато спроб. Спробуйте за годину.")
        hist.append(time.time())
        conn = _db(clients, name)
        try:
            if conn.execute("SELECT 1 FROM gcal WHERE cal=? AND who<>? AND off=0", (cal, who)).fetchone():
                raise staff.No("Цей календар уже підключено в цьому закладі.")
        finally:
            conn.close()
        code = "%04d" % secrets.randbelow(10000)
        try:
            if ask("GET", cal, maxResults=1, fields="accessRole").get("accessRole") not in ("writer", "owner"):
                raise staff.No("Календар відкрито лише для перегляду. Дайте нашій адресі право вносити зміни в події.")
            _drop_code(k)
            ev = ask("POST", cal, body={"summary": "Код: " + code, "description": "Впишіть цей код у кабінеті закладу. Подія зникне сама.",
                                        "start": {"date": now.date().isoformat()}, "end": {"date": (now.date() + timedelta(days=1)).isoformat()},
                                        "transparency": "transparent"})
        except Err as e:
            raise staff.No(NOACC if e.code in (403, 404) else "Немає звʼязку з Google. Спробуйте ще раз за хвилину.")
        _codes[k] = {"cal": cal, "h": hashlib.sha256(code.encode()).hexdigest(), "at": time.time(), "tries": 0, "ev": ev.get("id")}
        return {}
    if do == "no":
        _drop_code(k)
        return {}
    if do == "on":
        c = _codes.get(k)
        if not c or time.time() - c["at"] > CODE_TTL:
            _drop_code(k)
            raise staff.No("Код застарів. Перевірте календар ще раз.")
        c["tries"] += 1
        if not secrets.compare_digest(c["h"], hashlib.sha256(re.sub(r"\D", "", str(d.get("code") or "")).encode()).hexdigest()):
            if c["tries"] >= CODE_TRIES:
                _drop_code(k)
                raise staff.No("Забагато спроб. Перевірте календар ще раз.")
            raise staff.No("Код не підходить. Він у події на сьогодні, вгорі дня.")
        _drop_code(k)
        conn = _db(clients, name)
        try:
            conn.execute("DELETE FROM gcal_ev WHERE who=?", (who,))
            conn.execute("DELETE FROM gcal_busy WHERE who=?", (who,))
            conn.execute("INSERT OR REPLACE INTO gcal(who, cal, busy, at, err, off) VALUES(?,?,?,?,'',0)", (who, c["cal"], 0 if who == ALL else 1, time.time()))
            conn.commit()
        finally:
            conn.close()
        _next.pop(k, None)
        _next.pop(k + ("bad",), None)
        return {"msg": "Календар підключено. Майбутні записи зʼявляться в ньому за кілька секунд."}
    conn = _db(clients, name)
    try:
        if do == "busy" and who != ALL:
            conn.execute("UPDATE gcal SET busy=? WHERE who=?", (1 if d.get("on") else 0, who))
            conn.execute("DELETE FROM gcal_busy WHERE who=?", (who,))
        elif do == "off":
            conn.execute("UPDATE gcal SET off=1 WHERE who=?", (who,))
            conn.execute("DELETE FROM gcal_busy WHERE who=?", (who,))
        else:
            raise staff.No("Невідома дія.")
        conn.commit()
    finally:
        conn.close()
    _next.pop(k, None)
    _next.pop(k + ("bad",), None)
    return {"msg": "Календар відключено. Майбутні записи з нього приберемо."} if do == "off" else {}


def _drop_code(k):
    c = _codes.pop(k, None)
    if c and c.get("ev"):
        try:
            ask("DELETE", c["cal"], c["ev"])
        except Err:
            pass


# ─── записи → календар ───
def event_id(name, who, bid, cal):
    """Сталий номер події: повтор після обриву не створить другої."""
    return hashlib.sha1(("%s|%s|%s|%s" % (name, who, bid, cal)).encode("utf-8")).hexdigest()


def event(cfg, r, who):
    beg = datetime.fromisoformat(r["slot"])
    end = beg + timedelta(minutes=int(r["minutes"] or slots.default_minutes(cfg)))
    tz, cur = cfg.get("timezone") or "Europe/Kyiv", slots.biz_rules(cfg)["cur"]
    m = (r["master_name"] or "").split(" ")[0]
    ph = re.sub(r"\D", "", r["phone"] or "")
    lines = ["Клієнт: " + (r["name"] or "—"), "Телефон: +380" + ph[-9:] if len(ph) >= 9 else "", "Майстер: " + r["master_name"] if who == ALL and r["master_name"] else "",
             "Ціна: " + r["price"].replace("₴", cur) if r["price"] else "", "Коментар: " + r["comment"] if r["comment"] else "",
             "Чекаємо передоплату" if (r["deposit"] or 0) > 0 and not r["paid"] else "", "", "Перенести чи скасувати запис можна лише в кабінеті."]
    t = lambda x: {"dateTime": x.strftime("%Y-%m-%dT%H:%M:00"), "timeZone": tz}
    return {"summary": (m + ": " if who == ALL and m else "") + " · ".join(x for x in (r["service"], r["name"]) if x),
            "description": "\n".join(x for i, x in enumerate(lines) if x or i == 6), "start": t(beg), "end": t(end), "status": "confirmed"}


def _put(cal, eid, ev):
    try:
        ask("POST", cal, body=dict(ev, id=eid))
    except Err as e:
        if e.code != 409:
            raise
        ask("PUT", cal, eid, body=ev)


def _del(cal, eid):
    try:
        ask("DELETE", cal, eid)
    except Err as e:
        if e.code != 410 and e.code != 404:
            raise


def push(conn, name, cfg, g, now, limit=40):
    """Привести календар до ладу з записами. → чи лишилось ще."""
    who, cal, day = g["who"], g["cal"], now.date().isoformat()
    have = {r["bid"]: r for r in conn.execute("SELECT * FROM gcal_ev WHERE who=?", (who,))}
    want = {}
    if not g["off"]:
        for r in conn.execute("SELECT * FROM bookings WHERE status='new' AND slot>=?%s" % ("" if who == ALL else " AND master_id=?"),
                              (day,) + (() if who == ALL else (who,))):
            try:
                want[r["id"]] = (r["slot"][:10], event(cfg, r, who))
            except ValueError:
                continue
    todo = []
    for bid, (d, ev) in want.items():
        h = hashlib.sha1(json.dumps(ev, sort_keys=True).encode()).hexdigest()
        if bid not in have or have[bid]["h"] != h:
            todo.append((bid, d, ev, h))
    for bid, r in have.items():
        if bid not in want:
            if r["day"] >= day:                              # скасований, інший майстер або календар відключили
                todo.append((bid, r["day"], None, ""))
            elif g["off"]:
                conn.execute("DELETE FROM gcal_ev WHERE who=? AND bid=?", (who, bid))
    for bid, d, ev, h in todo[:limit]:
        eid = event_id(name, who, bid, cal)
        if ev:
            if bid in have:                                  # людина могла стерти подію сама — тоді повертаємо
                try:
                    ask("PUT", cal, eid, body=ev)
                except Err as e:
                    if e.code not in (404, 410):
                        raise
                    _put(cal, eid, ev)
            else:
                _put(cal, eid, ev)
            conn.execute("INSERT OR REPLACE INTO gcal_ev(who, bid, h, day) VALUES(?,?,?,?)", (who, bid, h, d))
        else:
            _del(cal, eid)
            conn.execute("DELETE FROM gcal_ev WHERE who=? AND bid=?", (who, bid))
        conn.commit()
    conn.commit()
    return len(todo) > limit


# ─── календар → зайнятий час ───
def spans(items, own, tz):
    """Події → {(день, з, до)} у хвилинах. Свої записи, «вільний» час і відхилені запрошення не рахуємо."""
    out = set()
    for x in items:
        if x.get("status") == "cancelled" or x.get("transparency") == "transparent" or x.get("id") in own:
            continue
        if any(a.get("self") and a.get("responseStatus") == "declined" for a in x.get("attendees") or []):
            continue
        s, e = x.get("start") or {}, x.get("end") or {}
        try:
            if s.get("date"):
                a, b = datetime.fromisoformat(s["date"]), datetime.fromisoformat(e.get("date") or s["date"])
            else:
                a, b = [datetime.fromisoformat(v["dateTime"].replace("Z", "+00:00")).astimezone(tz).replace(tzinfo=None) for v in (s, e)]
        except (KeyError, ValueError):
            continue
        day = a.replace(hour=0, minute=0, second=0, microsecond=0)
        while day < b and len(out) < 5000:
            nxt = day + timedelta(days=1)
            lo, hi = max(a, day), min(b, nxt)
            if hi > lo:
                out.add((day.strftime("%Y-%m-%d"), int((lo - day).total_seconds() // 60), -(-int((hi - day).total_seconds()) // 60)))
            day = nxt
    return out


def pull(conn, name, cfg, g, now):
    who, cal, items, page = g["who"], g["cal"], [], None
    far = now + timedelta(days=int(cfg.get("free_days_ahead", cfg.get("days_ahead", 30))) + 2)
    for _ in range(8):
        q = {"singleEvents": "true", "maxResults": 2500, "timeMin": now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(), "timeMax": far.replace(microsecond=0).isoformat(),
             "fields": "nextPageToken,items(id,status,transparency,start,end,attendees(self,responseStatus))"}
        if page:
            q["pageToken"] = page
        d = ask("GET", cal, **q)
        items += d.get("items") or []
        page = d.get("nextPageToken")
        if not page:
            break
    own = {event_id(name, who, r[0], cal) for r in conn.execute("SELECT id FROM bookings WHERE slot>=?", ((now - timedelta(days=2)).date().isoformat(),))}
    own |= {c["ev"] for c in list(_codes.values()) if c.get("ev")}
    got = spans(items, own, now.tzinfo)
    was = {(r["d"], r["a"], r["b"]) for r in conn.execute("SELECT d, a, b FROM gcal_busy WHERE who=?", (who,))}
    if got != was:
        conn.execute("DELETE FROM gcal_busy WHERE who=?", (who,))
        conn.executemany("INSERT INTO gcal_busy(who, d, a, b) VALUES(?,?,?,?)", [(who,) + x for x in sorted(got)])
        conn.commit()


def tick(clients, name, cfg_of, now_of):
    """Один заклад. Поки база не змінилась і час питати не настав — жодних запитів."""
    path, t = kab.db_path(clients, name), time.time()
    if not os.path.isfile(path):
        return
    stamp = slots._stamp(path)
    if _mark.get(name) == stamp and t < _next.get(name, 0):
        return
    conn = _db(clients, name)
    try:
        rows = conn.execute("SELECT * FROM gcal").fetchall()
        wake = t + 3600
        if rows:
            cfg = cfg_of(name)
            if not cfg:
                return
            now, gone = now_of(cfg), {r[0] for r in conn.execute("SELECT id FROM staff WHERE gone>0")}
            for g in rows:
                g, k = dict(g), (name, g["who"])
                if (g["who"] in gone or slots.zone(cfg).get("kill")) and not g["off"]:
                    g["off"] = 1
                    conn.execute("DELETE FROM gcal_busy WHERE who=?", (g["who"],))
                    if g["who"] in gone:
                        conn.execute("UPDATE gcal SET off=1 WHERE who=?", (g["who"],))
                    conn.commit()
                if t < _next.get(k + ("bad",), 0):           # немає доступу чи звʼязку: не смикаємо Google щосекунди
                    wake = min(wake, _next[k + ("bad",)])
                    continue
                err = ""
                try:
                    more = push(conn, name, cfg, g, now)
                    if more:
                        wake = t
                    elif g["off"] and conn.execute("SELECT off FROM gcal WHERE who=?", (g["who"],)).fetchone()[0]:
                        conn.execute("DELETE FROM gcal WHERE who=?", (g["who"],))
                        conn.commit()
                        continue
                    if g["busy"] and g["who"] != ALL and not g["off"]:
                        if t >= _next.get(k, 0):
                            pull(conn, name, cfg, g, now)
                            _next[k] = t + BUSY_EVERY
                        wake = min(wake, _next[k])
                except Err as e:
                    conn.rollback()
                    if e.code in (401, 403, 404):
                        if g["off"]:                         # доступ уже закрили — прибрати свої події не можемо
                            conn.execute("DELETE FROM gcal WHERE who=?", (g["who"],))
                            conn.execute("DELETE FROM gcal_ev WHERE who=?", (g["who"],))
                            conn.commit()
                            continue
                        err = "access"
                        conn.execute("DELETE FROM gcal_busy WHERE who=?", (g["who"],))
                    else:
                        err = g["err"]                       # звʼязок чи ліміт: мине само
                    _next[k + ("bad",)] = t + (300 if err == "access" else 30)
                    wake = min(wake, _next[k + ("bad",)])
                if err != g["err"]:
                    conn.execute("UPDATE gcal SET err=? WHERE who=? AND off=0", (err, g["who"]))
                conn.commit()
        _next[name] = wake
        _mark[name] = slots._stamp(path)
        if stamp != _mark[name] and rows:                    # базу змінили, поки ми працювали, — глянемо ще раз
            _next[name] = min(wake, t + 5)
    finally:
        conn.close()


def loop(clients, cfg_of, now_of):
    while True:
        if mail():
            for name in sorted(os.listdir(clients)):
                try:
                    tick(clients, name, cfg_of, now_of)
                except Exception as e:
                    print("gcal:", name, type(e).__name__, e, flush=True)
        time.sleep(3)
