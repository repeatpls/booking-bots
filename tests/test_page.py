# -*- coding: utf-8 -*-
"""Вміст сторінки з кабінету: чернетка, публікація, фото й відео."""
import io, json, os, shutil, sqlite3, subprocess, sys, tempfile, threading, time, urllib.request, urllib.error
R = []
def ok(c, l): R.append(bool(c)); print(("  OK   " if c else "  ПАДІННЯ ") + l)

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W = tempfile.mkdtemp()
for f in ("web.py", "slots.py", "miniapp.html", "kab.py", "media.py"):
    shutil.copy(os.path.join(SRC, f), W)
d = os.path.join(W, "clients", "lezo"); os.makedirs(d)
json.dump({"token": "1:secret", "business": "ЛЕЗО", "admin_ids": [77], "timezone": "Europe/Kyiv",
           "contacts": {"phone": "+380671009240"}, "services": [], "masters": []},
          open(d + "/config.json", "w"), ensure_ascii=False)
sqlite3.connect(d + "/zayavky.db").execute("CREATE TABLE bookings(id INTEGER PRIMARY KEY, status TEXT, slot TEXT, name TEXT, phone TEXT, chat_id INTEGER, username TEXT, source TEXT, created TEXT)").connection.commit()
json.dump({"clients": ["lezo"], "origins": ["*"]}, open(os.path.join(W, "site.json"), "w"))
sys.argv = [sys.argv[0], W, "0"]; sys.path.insert(0, W)
import web, kab
from http.server import ThreadingHTTPServer
srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % srv.server_address[1]
class NoRedir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None
op = urllib.request.build_opener(NoRedir)

def call(path, body=None, cookie="", ctype="application/json", raw=None, hdr=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(BASE + path, data=data)
    if cookie: req.add_header("Cookie", cookie)
    if data is not None: req.add_header("Content-Type", ctype)
    for k, v in (hdr or {}).items(): req.add_header(k, v)
    try:
        r = op.open(req, timeout=60); b = r.read(); h = dict(r.headers); c = r.status
    except urllib.error.HTTPError as e:
        b = e.read(); h = dict(e.headers); c = e.code
    try: return c, json.loads(b), h
    except ValueError: return c, b, h

tok = kab.new_login(os.path.join(W, "clients"), "lezo", 77)
c, j, h = call("/lezo/kabinet/?t=" + tok); COOK = h["Set-Cookie"].split(";")[0]

print("— чернетка й публікація")
c, j, h = call("/lezo/kabinet/api/page", cookie=COOK)
ok(c == 200 and j["draft"]["name"] == "ЛЕЗО" and j["draft"]["phone"] == "671009240" and j["pub"] is None, "стартова чернетка — з налаштувань бота")
c, j, h = call("/lezo/site/page")
ok(c == 200 and j["page"] is None, "поки нічого не опубліковано — сайт бере тексти дизайну")
c, j, h = call("/lezo/kabinet/api/page", {"draft": {"name": "ЛЕЗО", "sub": "барбершоп", "city": "Хмельницький", "street": "вул. Проскурівська 24",
              "lead": "x" * 500, "ig": "@lezo.barber", "tg": "https://t.me/lezo_barber", "phone": "+38 (067) 100-92-40",
              "faq": [{"q": "Чи можна без запису?", "a": "Можна."}, {"q": "", "a": ""}], "hack": "<script>",
              "hero": {"id": "x", "src": {"l": "../../config.json"}}, "tpl": 99}}, cookie=COOK)
D = j["draft"]
ok(c == 200 and j["dirty"] and len(D["lead"]) == 200, "довгий текст обрізано")
ok(D["ig"] == "lezo.barber" and D["tg"] == "lezo_barber" and D["phone"] == "671009240", "нік і телефон приведено до ладу")
ok(len(D["faq"]) == 1 and "hack" not in D and D["hero"] is None and D["tpl"] == 1, "зайве й чужі шляхи до файлів відкинуто")
c, j, h = call("/lezo/site/page")
ok(j["page"] is None, "чернетку клієнти не бачать")
c, j, h = call("/lezo/kabinet/api/publish", {"by": "Власник"}, cookie=COOK)
ok(c == 200 and not j["dirty"], "опубліковано")
c, j, h = call("/lezo/site/page")
ok(j["page"]["city"] == "Хмельницький" and j["page"]["faq"][0]["a"] == "Можна.", "сайт бачить опубліковане")
call("/lezo/kabinet/api/page", {"draft": dict(D, about="Новий текст")}, cookie=COOK)
c, j, h = call("/lezo/kabinet/api/undo", {}, cookie=COOK)
ok(c == 200 and j["draft"]["about"] == "" and not j["dirty"], "«Скасувати зміни» повертає опубліковане")

print("— фото")
from PIL import Image
im = Image.new("RGB", (3000, 2000), (180, 40, 40)); im.paste((20, 120, 200), (0, 0, 600, 2000))
ex = im.getexif(); ex[0x0112] = 6; ex[0x8825] = {2: (49, 25, 0)}           # поворот з телефона + геомітка
buf = io.BytesIO(); im.save(buf, "JPEG", exif=ex, quality=90); JPG = buf.getvalue()
c, j, h = call("/lezo/kabinet/api/media?kind=hero", raw=JPG, ctype="image/jpeg")
ok(c == 401, "без входу не приймає")
c, j, h = call("/lezo/kabinet/api/media?kind=hero", raw=JPG, ctype="image/jpeg", cookie=COOK, hdr={"Origin": "https://evil.example"})
ok(c == 403, "з чужого сайту не приймає")
c, j, h = call("/lezo/kabinet/api/media?kind=hero", raw=JPG, ctype="image/jpeg", cookie=COOK)
HERO = j
ok(c == 200 and set(j["src"]) == {"s", "m", "l"}, "три розміри")
md = os.path.join(d, "media")
ws = {k: Image.open(os.path.join(md, j["src"][k])).size for k in "sml"}
ok(ws["s"][0] == 400 and ws["m"][0] == 1200 and ws["l"][0] == 2000, "ширини 400 / 1200 / оригінал (менший за 2400)")
ok(ws["l"] == (2000, 3000), "фото з телефона повернуто правильною стороною")
big = Image.open(os.path.join(md, j["src"]["l"]))
ok(big.format == "WEBP" and not big.getexif(), "WEBP без EXIF і геомітки")
ok(os.path.getsize(os.path.join(md, j["src"]["l"])) < len(JPG), "легший за оригінал")
c, j, h = call("/lezo/site/m/" + HERO["src"]["m"])
ok(c == 200 and h.get("Content-Type") == "image/webp" and "immutable" in h.get("Cache-Control", ""), "віддається з довгим кешем")
c, j, h = call("/lezo/site/m/..%2Fconfig.json")
ok(c == 404, "чужі файли не віддаються")
lg = Image.new("RGBA", (300, 300), (0, 0, 0, 0)); buf = io.BytesIO(); lg.save(buf, "PNG")
c, j, h = call("/lezo/kabinet/api/media?kind=logo", raw=buf.getvalue(), ctype="image/png", cookie=COOK)
ok(c == 200 and Image.open(os.path.join(md, j["src"]["s"])).mode == "RGBA", "логотип зберігає прозорість")
c, j, h = call("/lezo/kabinet/api/media?kind=logo", raw=JPG + os.urandom(2200000), ctype="image/jpeg", cookie=COOK)
ok(c == 400 and "2 МБ" in j["error"], "логотип більший за 2 МБ — пояснення")
buf = io.BytesIO(); Image.new("RGB", (100, 80)).save(buf, "PNG")
c, j, h = call("/lezo/kabinet/api/media?kind=gal", raw=buf.getvalue(), ctype="image/png", cookie=COOK)
ok(c == 400 and "замале" in j["error"], "замале фото — пояснення")
c, j, h = call("/lezo/kabinet/api/media?kind=gal", raw=b"not an image at all" * 100, ctype="image/jpeg", cookie=COOK)
ok(c == 400 and "прочитати" in j["error"], "не картинка — пояснення")
c, j, h = call("/lezo/kabinet/api/page", {"draft": dict(D, hero=HERO, gal=[HERO] * 15)}, cookie=COOK)
ok(j["draft"]["hero"]["src"]["l"] == HERO["src"]["l"] and len(j["draft"]["gal"]) == 12, "своє фото в чернетці; галерея — до 12")

print("— відео")
vid = os.path.join(W, "v.mov")
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=30", "-f", "lavfi", "-i", "sine=f=440",
                "-t", "3", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", vid], check=True)
c, j, h = call("/lezo/kabinet/api/media?kind=hero", raw=open(vid, "rb").read(), ctype="video/quicktime", cookie=COOK)
ok(c == 400, "відео — лише в роботи майстра")
c, j, h = call("/lezo/kabinet/api/media?kind=work", raw=open(vid, "rb").read(), ctype="video/quicktime", cookie=COOK)
ok(c == 200 and j["state"] == "work", "відео прийнято, готується")
for _ in range(60):
    time.sleep(0.5); s = call("/lezo/kabinet/api/media?id=" + j["id"], cookie=COOK)[1]
    if s["state"] != "work": break
ok(s["state"] == "ready" and s["poster"], "перекодовано, є обкладинка")
pr = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", os.path.join(md, s["src"])], capture_output=True).stdout)
v = [x for x in pr["streams"] if x["codec_type"] == "video"][0]
ok(v["codec_name"] == "h264" and v["height"] == 720 and v["width"] == 1280, "H.264, 720p")
ok(any(x["codec_type"] == "audio" for x in pr["streams"]), "звук збережено")
c, b, h = call("/lezo/site/m/" + s["src"], hdr={"Range": "bytes=0-99"})
ok(c == 206 and len(b) == 100 and h.get("Content-Range", "").startswith("bytes 0-99/"), "відео грає частинами (Range)")
long_ = os.path.join(W, "l.mp4")
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:size=160x120:rate=5", "-t", "65", "-c:v", "libx264", "-preset", "ultrafast", long_], check=True)
c, j, h = call("/lezo/kabinet/api/media?kind=work", raw=open(long_, "rb").read(), ctype="video/mp4", cookie=COOK)
ok(c == 400 and "1 хвилини" in j["error"], "довше хвилини — пояснення")

srv.shutdown()
print("\n%d з %d" % (sum(R), len(R)))
sys.exit(0 if all(R) else 1)
