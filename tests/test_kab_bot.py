# -*- coding: utf-8 -*-
"""Бот: /kabinet дає посилання; зміни з кабінету доходять до групи й клієнта."""
import json, os, shutil, sqlite3, sys, tempfile
R = []
def ok(c, l): R.append(bool(c)); print(("  OK   " if c else "  ПАДІННЯ ") + l)
SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W = tempfile.mkdtemp()
for f in ("bot.py", "slots.py", "kab.py"):
    shutil.copy(os.path.join(SRC, f), W)
d = os.path.join(W, "clients", "lezo"); os.makedirs(d)
cfg = {"token": "1:x", "business": "ЛЕЗО", "admin_ids": [77], "timezone": "Europe/Kyiv",
       "miniapp_url": "https://botlids.duckdns.org/lezo/", "services": [{"id": "cut", "name": "Стрижка", "duration": 60}],
       "masters": [{"id": "oleh", "name": "Олег", "services": {"cut": "700 ₴"}}]}
json.dump(cfg, open(d + "/config.json", "w"), ensure_ascii=False)
sys.argv = [sys.argv[0], d]; sys.path.insert(0, W)
import bot
SENT, NOTES = [], []
bot.send = lambda chat, text, keyboard=None, **k: SENT.append((chat, text, keyboard))
bot.notify = lambda text, keyboard=None, client_chat=None, booking_id=None: NOTES.append(text)
bot.sheet_send = lambda *a, **k: None
bot.call = lambda method, **k: {"status": "member"} if k.get("user_id") == 55 else {"status": "left"}
bot.init_db()
bot.set_setting("group_id", "-100")

print("— /kabinet")
bot.send_kabinet(77)
url = SENT[-1][2]["inline_keyboard"][0][0]["url"]
ok(url.startswith("https://botlids.duckdns.org/lezo/kabinet/?t="), "власник отримує посилання")
con = sqlite3.connect(d + "/zayavky.db")
ok(con.execute("SELECT uid FROM web_login").fetchone()[0] == 77, "ключ записано для нього")
bot.send_kabinet(55)
ok("inline_keyboard" in json.dumps(SENT[-1][2] or {}), "учасник робочої групи теж")
bot.send_kabinet(99)
ok(SENT[-1][1].startswith("Кабінет — лише"), "чужим — відмова")

print("— події з кабінету")
con.execute("INSERT INTO bookings(chat_id, service, slot, name, phone, status, master_name) VALUES(321,'Стрижка','2026-12-24T17:00+02:00','Петро','+380501112233','new','Тарас')")
con.execute("INSERT INTO web_events(booking_id, kind, old_slot, by, created) VALUES(1,'move','2026-12-21T10:00+02:00','Ігор','x')")
con.commit()
SENT.clear(); bot.web_events_tick()
ok(NOTES and "Перенесення #1" in NOTES[-1] and "Ігор" in NOTES[-1], "група: перенесення, хто переніс")
ok(SENT and SENT[-1][0] == 321 and "перенесено" in SENT[-1][1], "клієнт отримав новий час")
con.execute("UPDATE bookings SET status='cancelled'"); con.execute("INSERT INTO web_events(booking_id, kind, old_slot, by, created) VALUES(1,'cancel','2026-12-24T17:00+02:00','Ігор','x')"); con.commit()
SENT.clear(); n = len(NOTES); bot.web_events_tick()
ok(len(NOTES) == n + 1 and "Скасування #1" in NOTES[-1], "група: скасування")
ok(SENT and "скасовано" in SENT[-1][1], "клієнт знає про скасування")
SENT.clear(); n = len(NOTES); bot.web_events_tick()
ok(len(NOTES) == n and not SENT, "двічі не шле")
print("— картка клієнта з бота")
bot.save_booking({"name": "Андрій", "phone": "+380673686360", "service_name": "Стрижка", "slot": "2026-12-25T10:00+02:00"}, 700, "", "Андрій К")
r = con.execute("SELECT name, username, chat_id, source, tg_name FROM clients WHERE phone='673686360'").fetchone()
ok(tuple(r) == ("Андрій", "", 700, "bot", "Андрій К"), "новий клієнт: імʼя, Telegram, імʼя в Telegram, джерело")
con.execute("UPDATE clients SET name='Андрій Коваль' WHERE phone='673686360'"); con.commit()
bid = bot.save_booking({"name": "Андрюха", "phone": "0673686360", "service_name": "Стрижка", "slot": "2026-12-26T10:00+02:00"}, 700, "andriy_k")
ok(con.execute("SELECT name FROM bookings WHERE id=?", (bid,)).fetchone()[0] == "Андрій Коваль", "наступний запис — з імʼям із бази")
ok(con.execute("SELECT username FROM clients WHERE phone='673686360'").fetchone()[0] == "andriy_k", "зʼявився нік — оновився в картці")
bot.save_booking({"name": "Мама", "phone": "0501230000", "service_name": "Стрижка", "slot": "2026-12-27T10:00+02:00", "for": "other"}, 700, "andriy_k")
ok(con.execute("SELECT chat_id FROM clients WHERE phone='501230000'").fetchone()[0] == 0, "запис за іншу людину не чіпляє чужий Telegram")
print("— «Поставити запитання» з сайту")
bot.reset_menu_button = lambda *a, **k: None
SENT.clear()
bot.handle_message({"chat": {"id": 901, "type": "private"}, "from": {"id": 901, "first_name": "Оля"}, "text": "/start ask"})
st = bot.get_state(901)
ok((st[0] if isinstance(st, tuple) else (st or {}).get("state", st)) == "question", "бот одразу в режимі питання")
ok(SENT and "Напишіть запитання" in SENT[-1][1], "людина бачить, що писати")
print("\n%d з %d" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
