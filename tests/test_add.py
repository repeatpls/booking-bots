# -*- coding: utf-8 -*-
"""Додавання запису працівником зі сторінки розкладу."""
import hashlib, hmac, http.client, json, os, shutil, sqlite3, sys, tempfile
import threading, urllib.parse
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer

W = tempfile.mkdtemp()
SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for f in ("web.py", "slots.py", "bot.py", "kab.py", "media.py"):
    shutil.copy(os.path.join(SRC, f), W)
shutil.copy(os.path.join(SRC, "miniapp.html"), W)
os.makedirs(os.path.join(W, "clients", "lezo"))

TOKEN = "111:AAA"
BOSS, STRANGER, GROUP = 777, 31337, -100500
cfg = json.load(open(os.path.join(SRC, "templates/barbershop.json"), encoding="utf-8"))
cfg.update({"token": TOKEN, "admin_ids": [BOSS], "timezone": "Europe/Kyiv"})
json.dump(cfg, open(os.path.join(W, "clients", "lezo", "config.json"), "w",
                    encoding="utf-8"), ensure_ascii=False)

# база з тією самою схемою, що й у бота
sys.path.insert(0, W)
os.chdir(W)
shutil.copy(os.path.join(W, "clients", "lezo", "config.json"),
            os.path.join(W, "config.json"))
import bot as botmod
botmod.call = lambda m, **p: {"message_id": 1}
botmod.init_db()
shutil.copy(os.path.join(W, "zayavky.db"),
            os.path.join(W, "clients", "lezo", "zayavky.db"))
import web

R = []
def ok(c, l): R.append(bool(c)); print(("  OK   " if c else "  ПАДІННЯ ") + l)

def init_data(token, uid, name="Олег"):
    user = json.dumps({"id": uid, "first_name": name}, separators=(",", ":"))
    fields = {"auth_date": str(int(__import__("time").time())), "user": user, "query_id": "x"}
    check = "\n".join("%s=%s" % (k, fields[k]) for k in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    sig = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    fields["hash"] = sig
    return urllib.parse.urlencode(fields)

web._member_cache.clear()
web.urllib.request.urlopen = lambda *a, **k: (_ for _ in ()).throw(OSError("off"))
srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_address[1]

def req(method, path, payload=None, uid=BOSS, token=TOKEN):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    try:
        if method == "GET":
            url = "%s%sinit=%s" % (path, "&" if "?" in path else "?",
                                   urllib.parse.quote(init_data(token, uid)))
            c.request("GET", url)
        else:
            payload = dict(payload or {})
            payload["init"] = init_data(token, uid)
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            c.request("POST", path, body,
                      {"Content-Type": "application/json",
                       "Content-Length": str(len(body))})
        r = c.getresponse()
        return r.status, json.loads(r.read().decode("utf-8"))
    finally:
        c.close()

def newest():
    cn = sqlite3.connect(os.path.join(W, "clients", "lezo", "zayavky.db"))
    cn.row_factory = sqlite3.Row
    try:
        return cn.execute("SELECT * FROM bookings ORDER BY id DESC"
                          " LIMIT 1").fetchone()
    finally:
        cn.close()

print("— довідник для форми")
code, j = req("GET", "/lezo/api/form")
ok(code == 200, "форма віддається власнику (%d)" % code)
ok(j["services"] and j["masters"], "є послуги й майстри")
ok(all("minutes" in s and "masters" in s for s in j["services"]),
   "у кожної послуги тривалість і хто її робить")
code, _ = req("GET", "/lezo/api/form", uid=STRANGER)
ok(code == 403, "стороннього до форми не пускають (%d)" % code)

M = cfg["masters"][0]
SID = [s for s in cfg["services"] if s["id"] in (M.get("services") or {})][0]["id"]
day = (datetime.now() + timedelta(days=3)).date()
for _ in range(10):
    code, j = req("GET", "/lezo/api/slots?d=%s&m=%s&s=%s" % (day, M["id"], SID))
    if j.get("times"):
        break
    day += timedelta(days=1)
DAY, HOUR = day.isoformat(), j["times"][0]
ok(code == 200 and j["times"], "вільні години під послугу знайшлись")

print("— календар показує, де є вільні години")
code, j = req("GET", "/lezo/api/freedays?m=%s&master=%s&s=%s"
              % (DAY[:7], M["id"], SID))
ok(code == 200, "календар віддається (%d)" % code)
ok(j.get("days", {}).get(DAY), "обраний день позначений як вільний")
ok("today" in j and "horizon" in j, "є межі, за які виходити не можна")
busy_day = (datetime.fromisoformat(DAY) - timedelta(days=90)).date().isoformat()
code, j2 = req("GET", "/lezo/api/freedays?m=%s&master=%s&s=%s"
               % (busy_day[:7], M["id"], SID))
ok(code == 200 and not j2["days"], "у минулому місяці вільних днів немає")
code, _ = req("GET", "/lezo/api/freedays?m=2026-1&master=%s&s=%s" % (M["id"], SID))
ok(code == 400, "кривий місяць відхилено")
code, _ = req("GET", "/lezo/api/freedays?m=%s&master=zzz&s=%s" % (DAY[:7], SID))
ok(code == 400, "неіснуючий майстер відхилено")

print("— запис додається")
code, j = req("POST", "/lezo/api/add", {
    "master": M["id"], "service": SID, "day": DAY, "time": HOUR,
    "name": "Андрій Коваль", "phone": "+380670001422",
    "username": "@andriy_kv", "comment": "Прийшов з вулиці"})
ok(code == 200 and j.get("ok"), "сервер прийняв (%d %s)" % (code, j))
r = newest()
ok(r and r["name"] == "Андрій Коваль", "імʼя збережене")
ok(r and r["phone"] == "+380670001422", "телефон збережений")
ok(r and r["username"] == "andriy_kv", "собачку з ніка прибрано")
ok(r and r["slot"][:10] == DAY and r["slot"][11:16] == HOUR, "час збережений")
ok(r and r["master_id"] == M["id"], "майстер збережений")
ok(r and r["minutes"] == next(s["duration"] for s in cfg["services"]
                              if s["id"] == SID), "тривалість з послуги")
ok(r and r["price"] == M["services"][SID], "ціна саме цього майстра")
ok(r and r["chat_id"] == 0, "чату клієнта немає — він боту не писав")
ok(r and r["announced"] == 0, "запис чекає на оголошення в групі")
ok(r and "Олег" in (r["source"] or ""), "видно, хто додав")

print("— вартість і передоплата")
free = req("GET", "/lezo/api/slots?d=%s&m=%s&s=%s" % (DAY, M["id"], SID))[1]["times"]
H = free[0]
code, j = req("POST", "/lezo/api/add", {
    "master": M["id"], "service": SID, "day": DAY, "time": H,
    "name": "Петро Дорогий", "phone": "+380670002233",
    "price": "900 ₴", "deposit": 300})
ok(code == 200, "запис із ціною та передоплатою прийнято (%d)" % code)
r = newest()
ok(r and r["price"] == "900 ₴", "ціна збережена така, як вписали")
ok(r and r["deposit"] == 300, "передоплата збережена")
ok(r and r["paid"] == 0, "але не позначена оплаченою")
free = req("GET", "/lezo/api/slots?d=%s&m=%s&s=%s" % (DAY, M["id"], SID))[1]["times"]
code, j = req("POST", "/lezo/api/add", {
    "master": M["id"], "service": SID, "day": DAY, "time": free[0],
    "name": "Хтось", "phone": "+380670002244",
    "price": "500 ₴", "deposit": 900})
ok(code == 400 and "більша" in j.get("error", ""),
   "передоплату більшу за вартість не приймає")
code, j = req("GET", "/lezo/api/form")
ok("deposit" in j, "форма знає налаштування передоплати закладу")
ok(all("by" in s for s in j["services"]), "є ціни окремих майстрів")

print("— та сама година вдруге не проходить")
code, j = req("POST", "/lezo/api/add", {
    "master": M["id"], "service": SID, "day": DAY, "time": HOUR,
    "name": "Інший Клієнт", "phone": "+380670001999"})
ok(code == 409, "зайнятий час відхилено (%d)" % code)
ok("зайняли" in j.get("error", ""), "людині пояснили причину")

print("— перевірки полів")
base = {"master": M["id"], "service": SID, "day": DAY, "time": HOUR}
free = req("GET", "/lezo/api/slots?d=%s&m=%s&s=%s" % (DAY, M["id"], SID))[1]["times"]
H2 = free[0] if free else HOUR
code, j = req("POST", "/lezo/api/add", dict(base, time=H2, name="",
                                            phone="+380670001111"))
ok(code == 400 and "мʼя" in j["error"], "без імені не приймає")
code, j = req("POST", "/lezo/api/add", dict(base, time=H2, name="Хтось",
                                            phone="123"))
ok(code == 400 and "елефон" in j["error"], "кривий телефон не приймає")
code, j = req("POST", "/lezo/api/add", dict(base, time=H2, service="нема",
                                            name="Хтось", phone="+380670001111"))
ok(code == 400, "неіснуюча послуга не приймає")
code, j = req("POST", "/lezo/api/add", dict(base, time=H2, master="нема",
                                            name="Хтось", phone="+380670001111"))
ok(code == 400, "неіснуючий майстер не приймає")

print("— чужі сюди не пишуть")
code, j = req("POST", "/lezo/api/add", dict(base, time=H2, name="Хтось",
                                            phone="+380670001111"), uid=STRANGER)
ok(code == 403, "сторонній не може додати запис (%d)" % code)
code, j = req("POST", "/lezo/api/add", dict(base, time=H2, name="Хтось",
                                            phone="+380670001111"), token="222:BBB")
ok(code == 401, "чужий підпис відхилено (%d)" % code)
srv.shutdown()

print("— бот оголошує такий запис у групі")
SENT = []
botmod.call = lambda m, **p: (SENT.append((m, p)), {"message_id": len(SENT)})[1]
shutil.copy(os.path.join(W, "clients", "lezo", "zayavky.db"),
            os.path.join(W, "zayavky.db"))
botmod.set_setting("group_id", GROUP)
botmod.announce_tick()
texts = [p.get("text", "") for m, p in SENT if m == "sendMessage"]
ok(any("Андрій Коваль" in t for t in texts), "команда побачила новий запис")
ok(any("Олег" in t and "через розклад" in t for t in texts),
   "вказано, хто його додав")
with botmod.db() as conn:
    left = conn.execute("SELECT count(*) n FROM bookings"
                        " WHERE announced=0").fetchone()["n"]
ok(left == 0, "повторно оголошувати не буде")
SENT.clear()
botmod.announce_tick()
ok(not SENT, "другий виклик нічого не шле")

print("— сторінка знає про кнопку")
page = open(os.path.join(W, "miniapp.html"), encoding="utf-8").read()
ok("function plus_button" in page and 'className = "plus"' in page,
   "кнопка «плюс» є")
ok("FREE || document.getElementById" in page,
   "у клієнтському режимі кнопка не зʼявляється")
ok('post("add"' in page and "f-phone" in page, "форма шле запит на сервер")
ok("function load_days" in page and 'api("freedays"' in page,
   "дата обирається у власному календарі")
ok('type="date"' not in page, "рідного поля дати більше немає")
ok("function deposit_sum" in page and "f-depval" in page,
   "у формі є передоплата сумою і відсотком")
ok("function service_price" in page and "sv.by[mid]" in page,
   "ціна береться з прайсу саме цього майстра")
ok('id="f-depbox"' in page and "classList.toggle(\"hide\"" in page,
   "передоплата вмикається без перемальовування форми")
ok(page.count("showAdd()") == 2,
   "showAdd викликається лише з кнопки «плюс», а не з полів")
ok("form.price = service_price(form.service, form.master)" in page,
   "при зміні майстра ціна перераховується")
ok(".plus::before" in page and "translate(-50%,-50%)" in page,
   "плюс намальований смужками по центру кола")
ok('el.textContent = "+"' not in page, "символ «+» більше не використовується")

print("\n%d з %d" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
