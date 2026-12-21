# -*- coding: utf-8 -*-
"""Запис із сайту: тільки те, що й так видно в боті; запис лягає в базу для бота."""
import json, os, shutil, sqlite3, sys, tempfile, threading, urllib.request, urllib.error
from datetime import datetime, timedelta
R = []
def ok(c, l): R.append(bool(c)); print(("  OK   " if c else "  ПАДІННЯ ") + l)

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W = tempfile.mkdtemp()
for f in ("web.py", "slots.py", "miniapp.html", "kab.py", "media.py"):
    shutil.copy(os.path.join(SRC, f), W)

def make_client(name, rows):
    d = os.path.join(W, "clients", name)
    os.makedirs(d)
    cfg = {"token": "1:secret-" + name, "business": name.upper(), "admin_ids": [1],
           "timezone": "Europe/Kyiv", "slot_minutes": 30, "min_lead_minutes": 0,
           "workdays": [0, 1, 2, 3, 4, 5, 6], "work_start": "10:00", "work_end": "20:00",
           "services": [{"id": "cut", "name": "Стрижка", "duration": 60, "price": "600 ₴"},
                        {"id": "beard", "name": "Борода", "duration": 30, "price": "400 ₴"}],
           "masters": [{"id": "oleh", "name": "Олег", "services": {"cut": "700 ₴", "beard": "500 ₴"}},
                       {"id": "taras", "name": "Тарас", "services": {"cut": "500 ₴"}}]}
    json.dump(cfg, open(d + "/config.json", "w", encoding="utf-8"), ensure_ascii=False)
    c = sqlite3.connect(d + "/zayavky.db")
    c.execute("""CREATE TABLE bookings(id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER, username TEXT, service TEXT, slot TEXT, name TEXT,
        phone TEXT, comment TEXT, status TEXT, created TEXT, master_id TEXT,
        master_name TEXT, price TEXT, minutes INTEGER, deposit INTEGER,
        paid INTEGER DEFAULT 0, discount INTEGER, source TEXT, announced INTEGER DEFAULT 1, claim TEXT)""")
    for r in rows:
        c.execute("INSERT INTO bookings(service, slot, name, phone, status, master_id, master_name,"
                  " price, minutes) VALUES(?,?,?,?,?,?,?,?,?)", r)
    c.commit(); c.close()

TOM = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
make_client("lezo", [("Стрижка", TOM + "T12:00+02:00", "Петро Секретний", "+380501112233", "new", "oleh", "Олег", "700 ₴", 60)])
make_client("closed", [])
json.dump({"clients": ["lezo"], "origins": ["https://zapys.com.ua"]},
          open(os.path.join(W, "site.json"), "w"))

sys.argv = [sys.argv[0], W, "0"]; sys.path.insert(0, W)
import web
from http.server import ThreadingHTTPServer
srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % srv.server_address[1]
ORIGIN = "https://zapys.com.ua"

def call(path, body=None, origin=ORIGIN, method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if origin: req.add_header("Origin", origin)
    if data: req.add_header("Content-Type", "application/json")
    try:
        r = urllib.request.urlopen(req, timeout=10)
        raw = r.read(); return r.status, (json.loads(raw) if raw else {}), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read(); return e.code, (json.loads(raw) if raw else {}), dict(e.headers)

print("— що видно сайту")
c, j, h = call("/lezo/site/info")
ok(c == 200 and [s["id"] for s in j["services"]] == ["cut", "beard"], "послуги з цінами")
ok(h.get("Access-Control-Allow-Origin") == ORIGIN, "дозвіл для сайту закладу")
ok("token" not in json.dumps(j) and "admin_ids" not in json.dumps(j), "без токена й службових даних")
c, j, h = call("/lezo/site/free?d=" + TOM + "&s=cut")
txt = json.dumps(j, ensure_ascii=False)
ok(c == 200 and len(j["free"]) == 2, "вільні години обох майстрів, що роблять стрижку")
ok("Петро" not in txt and "+38050" not in txt, "чужих імен і телефонів немає")
olehs = [x for x in j["free"] if x["id"] == "oleh"][0]
ok("12:00" not in olehs["times"] and "12:30" not in olehs["times"], "зайнята година Олега зникла")
ok("12:00" in [x for x in j["free"] if x["id"] == "taras"][0]["times"], "у Тараса 12:00 вільно")
c, j, h = call("/lezo/site/free?d=" + TOM + "&s=beard")
ok([x["id"] for x in j["free"]] == ["oleh"], "бороду робить лише Олег")
c, j, h = call("/lezo/site/days?s=cut")
ok(c == 200 and TOM in j["days"], "дні з вільними годинами")

print("— сторінка й фото")
open(os.path.join(W, "site.html"), "w").write("<!doctype html><title>site</title>")
req = urllib.request.urlopen(BASE + "/lezo/site/", timeout=10)
ok(req.status == 200 and b"site" in req.read(), "сторінка закладу віддається")
try:
    urllib.request.urlopen(BASE + "/closed/site/", timeout=10); ok(False, "закритий заклад без сторінки")
except urllib.error.HTTPError as e:
    ok(e.code == 404, "закритий заклад без сторінки")
for bad in ("/lezo/site/img/config.json", "/lezo/site/img/..%2Fconfig.json", "/lezo/site/img/zayavky.db"):
    try:
        urllib.request.urlopen(BASE + bad, timeout=10); ok(False, "не віддає " + bad)
    except urllib.error.HTTPError as e:
        ok(e.code == 404, "не віддає службові файли: " + bad)

print("— хто може звертатися")
c, j, h = call("/closed/site/info")
ok(c == 404, "заклад без увімкненого сайту закритий")
c, j, h = call("/lezo/site/info", origin="https://chuzhyi.example")
ok(c == 404, "чужий сайт не пускаємо")
c, j, h = call("/lezo/site/book", method="OPTIONS")
ok(c == 204 and h.get("Access-Control-Allow-Methods"), "попередній запит браузера")

print("— запис")
B = {"service": "cut", "day": TOM, "time": "12:00", "name": "Марко", "phone": "097 111 22 33"}
c, j, h = call("/lezo/site/book", dict(B, master="oleh"))
ok(c == 409, "на зайняту годину Олега не записує")
c, j, h = call("/lezo/site/book", dict(B, phone="12345"))
ok(c == 400 and "телефон" in j["error"], "неправильний телефон")
c, j, h = call("/lezo/site/book", dict(B, name=""))
ok(c == 400, "без імені не записує")
c, j, h = call("/lezo/site/book", B)
ok(c == 200 and j["ok"] and j["master"] == "Тарас", "без майстра — записує до вільного (Тарас)")
ok(j["price"] == "500 ₴", "ціна майстра")
bid = j["id"]
db = sqlite3.connect(os.path.join(W, "clients", "lezo", "zayavky.db")); db.row_factory = sqlite3.Row
row = db.execute("SELECT * FROM bookings WHERE id=?", (bid,)).fetchone()
ok(row["announced"] == 0 and row["source"] == "сайт", "бот повідомить групу (announced=0, з сайту)")
ok(row["phone"] == "+380971112233", "телефон у єдиному вигляді")
ok(row["claim"] and len(row["claim"]) == 16, "є ключ, щоб прив'язати запис до Telegram")
c, j, h = call("/lezo/site/book", B)
ok(c == 409, "ту саму годину вдруге не дає")
c, j, h = call("/lezo/site/free?d=" + TOM + "&s=cut")
ok(all("12:00" not in x["times"] for x in j["free"]), "12:00 зникла в обох")

print("— захист")
c, j, h = call("/lezo/site/book", dict(B, time="15:00", website="http://spam"))
ok(c == 200 and j["id"] == 0, "робот з пастки отримує «ок», але запису немає")
n0 = db.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
codes = [call("/lezo/site/book", dict(B, time="1%d:00" % (k + 3)))[0] for k in range(5)]
ok(429 in codes, "забагато записів з однієї адреси — стоп")
ok(db.execute("SELECT COUNT(*) FROM bookings").fetchone()[0] - n0 <= 5, "не більше 5 за 15 хвилин")

srv.shutdown()
print()
print("%d з %d" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
