# -*- coding: utf-8 -*-
"""Кабінет працівників: вхід посиланням з бота, записи, додати, перенести, скасувати."""
import json, os, shutil, sqlite3, sys, tempfile, threading, time, urllib.request, urllib.error
from datetime import datetime, timedelta

import _setup
R = []
def ok(c, l): R.append(bool(c)); print(("  OK   " if c else "  ПАДІННЯ ") + l)

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W = tempfile.mkdtemp()
_setup.code(W)
open(os.path.join(W, "kabinet.html"), "w").write("<!doctype html><title>kab</title>")

d = os.path.join(W, "clients", "lezo"); os.makedirs(d)
cfg = {"token": "1:secret", "business": "ЛЕЗО", "admin_ids": [77],
       "timezone": "Europe/Kyiv", "slot_minutes": 30, "min_lead_minutes": 0,
       "workdays": [0, 1, 2, 3, 4, 5, 6], "work_start": "10:00", "work_end": "20:00",
       "services": [{"id": "cut", "name": "Стрижка", "duration": 60, "price": "600 ₴"},
                    {"id": "beard", "name": "Борода", "duration": 30, "price": "400 ₴"}],
       "masters": [{"id": "oleh", "name": "Олег", "services": {"cut": "700 ₴", "beard": "500 ₴"}},
                   {"id": "taras", "name": "Тарас", "services": {"cut": "500 ₴"}}]}
json.dump(cfg, open(d + "/config.json", "w", encoding="utf-8"), ensure_ascii=False)
TOM = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
c = sqlite3.connect(d + "/zayavky.db")
c.execute("""CREATE TABLE bookings(id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER, username TEXT, service TEXT, slot TEXT, name TEXT,
    phone TEXT, comment TEXT, status TEXT, created TEXT, master_id TEXT,
    master_name TEXT, price TEXT, minutes INTEGER, deposit INTEGER,
    paid INTEGER DEFAULT 0, discount INTEGER, source TEXT, announced INTEGER DEFAULT 1, claim TEXT)""")
c.execute("CREATE TABLE reminders(booking_id INTEGER, minutes INTEGER, sent_at TEXT)")
c.execute("INSERT INTO bookings(chat_id, service, slot, name, phone, status, master_id, master_name, price, minutes)"
          " VALUES(555,'Стрижка',?,'Петро','+380501112233','new','oleh','Олег','700 ₴',60)",
          (TOM + "T12:00+02:00",))
c.execute("INSERT INTO reminders VALUES(1, 60, 'x')")
c.commit(); c.close()

sys.argv = [sys.argv[0], W, "0"]; sys.path.insert(0, W)
import web, kab
from http.server import ThreadingHTTPServer
srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
HOST = "127.0.0.1:%d" % srv.server_address[1]
BASE = "http://" + HOST

class NoRedir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None
opener = urllib.request.build_opener(NoRedir)

def call(path, body=None, cookie="", ctype="application/json", origin=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data)
    if cookie: req.add_header("Cookie", cookie)
    if data: req.add_header("Content-Type", ctype)
    if origin: req.add_header("Origin", origin)
    try:
        r = opener.open(req, timeout=10)
        raw = r.read(); h = dict(r.headers)
        try: return r.status, json.loads(raw), h
        except ValueError: return r.status, raw, h
    except urllib.error.HTTPError as e:
        raw = e.read(); h = dict(e.headers)
        try: return e.code, json.loads(raw), h
        except ValueError: return e.code, raw, h

print("— вхід")
c, j, h = call("/lezo/kabinet/api/me")
ok(c == 401, "без входу даних немає")
c, j, h = call("/lezo/kabinet/")
ok(c == 200 and "Кабінет</title>".encode() in j, "сторінка кабінету віддається, у вкладці назва закладу")
c, j, h = call("/lezo/kabinet/?t=" + "x" * 30)
ok(c == 302 and h.get("Location", "").endswith("?e=1") and "Set-Cookie" not in h, "чужий ключ не пускає")
tok = kab.new_login(os.path.join(W, "clients"), "lezo", 77)
c, j, h = call("/lezo/kabinet/?t=" + tok)
ck = h.get("Set-Cookie", "")
ok(c == 302 and ck.startswith("zk_lezo=") and "HttpOnly" in ck and "Secure" in ck, "ключ з бота → вхід у cookie")
ok(h.get("Location") == "/lezo/kabinet/", "ключ прибрано з адреси")
COOK = ck.split(";")[0]
c, j, h = call("/lezo/kabinet/?t=" + tok)
ok("Set-Cookie" not in h, "ключ одноразовий")
old = kab.new_login(os.path.join(W, "clients"), "lezo", 77)
con = sqlite3.connect(d + "/zayavky.db"); con.execute("UPDATE web_login SET created=created-700 WHERE token=?", (old,)); con.commit(); con.close()
c, j, h = call("/lezo/kabinet/?t=" + old)
ok("Set-Cookie" not in h, "ключ старший за 10 хвилин не діє")

print("— дані")
c, j, h = call("/lezo/kabinet/api/me", cookie=COOK)
ok(c == 200 and j["me"]["role"] == "owner" and [m["short"] for m in j["masters"]] == ["Олег", "Тарас"], "заклад, майстри, власник")
ok("secret" not in json.dumps(j), "без токена бота")
c, j, h = call("/lezo/kabinet/api/rows?a=%s&b=%s" % (TOM, TOM), cookie=COOK)
ok(c == 200 and len(j["rows"]) == 1 and j["rows"][0]["name"] == "Петро", "записи дня з іменем і телефоном")
c, j, h = call("/lezo/kabinet/api/free?d=%s&s=cut" % TOM, cookie=COOK)
ol = [m for m in j["masters"] if m["id"] == "oleh"][0]
ok("12:00" not in ol["times"] and "13:00" in ol["times"], "вільні години без зайнятих")

print("— додати")
c, j, h = call("/lezo/kabinet/api/add", {"name": "Іван", "phone": "0671234567", "service": "cut",
             "master": "oleh", "day": TOM, "time": "12:00", "by": "Ігор"}, cookie=COOK)
ok(c == 409, "на зайняту годину не додає")
c, j, h = call("/lezo/kabinet/api/add", {"name": "Іван", "phone": "0671234567", "service": "beard",
             "master": "taras", "day": TOM, "time": "15:00"}, cookie=COOK)
ok(c == 400, "майстер без цієї послуги — відмова")
c, j, h = call("/lezo/kabinet/api/add", {"name": "Іван", "phone": "0671234567", "service": "cut",
             "master": "taras", "day": TOM, "time": "12:00", "by": "Ігор"}, cookie=COOK)
ok(c == 200 and j["id"] == 2, "запис додано")
con = sqlite3.connect(d + "/zayavky.db"); con.row_factory = sqlite3.Row
r = con.execute("SELECT * FROM bookings WHERE id=2").fetchone()
WHO = call("/lezo/kabinet/api/me", cookie=COOK)[1]["me"]["name"]          # автора бере сервер із входу, а не з запиту
ok(r["announced"] == 0 and r["source"] == WHO and r["price"] == "500 ₴", "бот повідомить групу; ціна майстра")
c, j, h = call("/lezo/kabinet/api/add", {"name": "X", "phone": "0671234567", "service": "cut",
             "master": "taras", "day": TOM, "time": "16:00"})
ok(c == 401, "без входу не додає")
c, j, h = call("/lezo/kabinet/api/add", {"name": "X"}, cookie=COOK, ctype="text/plain")
ok(c == 415, "лише JSON (захист від чужих форм)")
c, j, h = call("/lezo/kabinet/api/add", {"name": "X"}, cookie=COOK, origin="https://evil.example")
ok(c == 403, "чужий сайт — відмова")

print("— перенести")
c, j, h = call("/lezo/kabinet/api/free?d=%s&s=cut&m=oleh&skip=1" % TOM, cookie=COOK)
ok("12:00" in j["masters"][0]["times"], "при перенесенні своя година показується вільною")
c, j, h = call("/lezo/kabinet/api/move", {"id": 1, "day": TOM, "time": "12:30"}, cookie=COOK)
ok(c == 200 and "T12:30" in j["slot"], "можна зсунути на пів години в межах свого часу")
c, j, h = call("/lezo/kabinet/api/move", {"id": 1, "day": TOM, "time": "12:00", "master": "taras"}, cookie=COOK)
ok(c == 409, "на зайняту годину іншого майстра — ні")
c, j, h = call("/lezo/kabinet/api/move", {"id": 1, "day": TOM, "time": "17:00", "master": "taras", "by": "Ігор"}, cookie=COOK)
r = con.execute("SELECT * FROM bookings WHERE id=1").fetchone()
ok(c == 200 and r["master_id"] == "taras" and r["price"] == "500 ₴" and "T17:00" in r["slot"], "перенесено до іншого майстра")
ok(con.execute("SELECT COUNT(*) FROM reminders WHERE booking_id=1").fetchone()[0] == 0, "нагадування підуть заново")
ev = con.execute("SELECT kind, by FROM web_events ORDER BY id").fetchall()
ok([tuple(e) for e in ev] == [("move", WHO), ("move", WHO)], "бот отримає подію для групи й клієнта")

print("— скасувати")
c, j, h = call("/lezo/kabinet/api/cancel", {"id": 1, "by": "Ігор"}, cookie=COOK)
r = con.execute("SELECT status FROM bookings WHERE id=1").fetchone()
ok(c == 200 and r[0] == "cancelled", "скасовано")
c, j, h = call("/lezo/kabinet/api/cancel", {"id": 1}, cookie=COOK)
ok(c == 409, "двічі не скасовує")
c, j, h = call("/lezo/kabinet/api/free?d=%s&s=cut&m=taras" % TOM, cookie=COOK)
ok("17:00" in j["masters"][0]["times"], "година звільнилась")

print("— база клієнтів")
c, j, h = call("/lezo/kabinet/api/rows?a=%s&b=%s" % (TOM, TOM), cookie=COOK)
cl = {x["phone"]: x for x in j["clients"]}
ok("501112233" in cl and cl["501112233"]["name"] == "Петро" and cl["501112233"]["chat_id"] == 555, "старі записи стали картками (з Telegram)")
ok(cl["501112233"]["source"] == "bot" and cl["671234567"]["source"] == "manual", "видно, звідки клієнт")
c, j, h = call("/lezo/kabinet/api/add", {"name": "Ваня", "phone": "+38 (067) 123-45-67", "service": "cut",
             "master": "taras", "day": TOM, "time": "18:00"}, cookie=COOK)
r = con.execute("SELECT name FROM bookings WHERE id=?", (j["id"],)).fetchone()
ok(r[0] == "Іван", "той самий номер — імʼя з бази, а не нове")
c, j, h = call("/lezo/kabinet/api/note", {"phone": "0501112233", "note": "Просить тихо", "by": "Олег"}, cookie=COOK)
r = con.execute("SELECT note, note_by FROM clients WHERE phone='501112233'").fetchone()
ok(c == 200 and r[0] == "Просить тихо" and r[1] == WHO, "нотатка зберігається з автором із входу")
c, j, h = call("/lezo/kabinet/api/client", {"name": "Олена", "phone": "0937776655", "tg": "@olena"}, cookie=COOK)
ok(c == 200, "новий клієнт без запису")
c, j, h = call("/lezo/kabinet/api/client", {"name": "Хтось", "phone": "+380937776655"}, cookie=COOK)
ok(c == 409 and "Олена" in j["error"], "дубль номера не створює")

print("— вихід")
c, j, h = call("/lezo/kabinet/api/logout", {}, cookie=COOK)
c, j, h = call("/lezo/kabinet/api/me", cookie=COOK)
ok(c == 401, "після виходу cookie не діє")
srv.shutdown()
print("\n%d з %d" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
