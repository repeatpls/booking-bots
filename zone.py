# -*- coding: utf-8 -*-
"""«Обережна зона»: призупинити запис, вивантажити базу, передати володіння, видалити заклад.

Стан лежить у settings «zone». Видалений заклад 30 днів можна відновити, потім дані клієнтів стираються назавжди.
"""
import html
import io
import os
import re
import shutil
import sqlite3
import time
import zipfile
from datetime import datetime

import kab
import mailer
import slots
import staff
import tgbot

KEEP = 30 * 86400                 # скільки днів після видалення можна відновити
HAND_TTL = 3 * 86400              # скільки чекаємо згоди нового власника
MON = ("січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня", "листопада", "грудня")


def _day(ts, now):
    d = datetime.fromtimestamp(ts, now.tzinfo)
    return "%d %s" % (d.day, MON[d.month - 1])


def _hand(z):
    h = z.get("hand") or {}
    return h if h and time.time() - h["at"] < HAND_TTL else {}


def state(conn, cfg, me, now):
    """Що показати цій людині у кабінеті."""
    z = kab._kv_get(conn, "zone") or {}
    out = {"stop": 1 if z.get("stop") else 0, "kill": _day(z["kill"] + KEEP, now) if z.get("kill") else ""}
    if me["role"] != "owner":
        return out
    top, h = staff.top_id(conn), _hand(z)
    ppl = [p for p in staff.people(conn, cfg, now, me["id"]) if p["role"] == "owner"]
    out["top"] = 1 if me["id"] == top else 0
    out["cand"] = [{"id": p["id"], "name": p["name"]} for p in ppl if p["id"] != me["id"] and p["mail"]]
    out["future"] = conn.execute("SELECT COUNT(*) FROM bookings WHERE status='new' AND slot >= ?",
                                 (now.isoformat(timespec="minutes"),)).fetchone()[0]
    if h:
        to = staff.get(conn, cfg, h["to"])
        out["hand"] = {"name": to["name"] if to else "", "mine": 1 if h["to"] == me["id"] else 0}
    return out


def _letters(clients, name, cfg, to, subject, lines, link, label):
    """Лист кожному з to. Без пошти на сервері — тихо пропускаємо."""
    e = html.escape
    body = staff._page("".join('<p style="font-size:15px;line-height:1.55;color:#38443E;margin:0 0 12px">%s</p>' % e(x) for x in lines)
                       + '<a href="%s" style="display:inline-block;background:#1E3D31;color:#FFFFFF;text-decoration:none;font-size:15px;'
                         'font-weight:bold;padding:15px 34px;border-radius:2px">%s</a>' % (e(link), e(label)))
    ok = 0
    for m in dict.fromkeys(x for x in to if x):
        if mailer.ready() and staff.mail_quota(os.path.dirname(os.path.abspath(__file__))):
            ok += 1 if mailer.send(m, subject, "\n\n".join(lines) + "\n\n" + link + "\n", body) else 0
    return ok


def act(clients, name, cfg, me, d, now, link, biz):
    """Одна дія. → {"msg"}; відмова — staff.No."""
    if me["role"] != "owner":
        raise staff.No("Це може зробити лише власник.")
    do, conn, mail = str(d.get("do") or ""), kab.rw(clients, name), None
    try:
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        z = kab._kv_get(conn, "zone") or {}
        top, h = staff.top_id(conn), _hand(z)
        if z.get("kill") and do != "back":
            raise staff.No("Заклад видалено. Спершу відновіть його.")
        if do in ("hand", "unhand", "kill", "back") and me["id"] != top:
            raise staff.No("Це може зробити лише головний власник.")
        if do == "stop":
            z["stop"] = 1 if d.get("on") else 0
            msg = "Запис призупинено. Сторінка працює, а записатися поки не можна." if z["stop"] else "Запис знову відкрито."
        elif do == "hand":
            p = staff.get(conn, cfg, str(d.get("id") or ""))
            if not p or p["role"] != "owner" or p["id"] == me["id"] or not p["email"]:
                raise staff.No("Передати можна лише співвласнику, у якого вказана пошта.")
            z["hand"] = {"to": p["id"], "at": time.time()}
            mail = ([p["email"]], "Вам передають заклад " + biz,
                    ["%s передає вам заклад «%s»." % (me["name"], biz),
                     "Щоб стати головним власником, увійдіть у кабінет, відкрийте «Налаштування» і внизу натисніть «Прийняти».",
                     "Не чекали цього листа? Просто нічого не натискайте: через 3 дні пропозиція скасується сама."], "Відкрити кабінет")
            msg = "%s отримає лист. Коли натисне «Прийняти» в кабінеті, заклад перейде до цієї людини." % p["name"]
        elif do == "unhand":
            z.pop("hand", None)
            msg = "Передачу скасовано."
        elif do in ("take", "refuse"):
            if h.get("to") != me["id"]:
                raise staff.No("Ця пропозиція вже не діє.")
            z.pop("hand", None)
            if do == "take":
                z["own"] = me["id"]
            msg = "Тепер ви головний власник закладу. Попередній власник лишився співвласником." if do == "take" else "Ви відмовились. Нічого не змінилось."
        elif do == "kill":
            if " ".join(str(d.get("name") or "").split()) != " ".join(biz.split()):
                raise staff.No("Назва не збігається.")
            z["kill"] = time.time()
            z.pop("hand", None)
            to = [r[0] for r in conn.execute("SELECT email FROM staff WHERE gone=0 AND role='owner'")] + [slots.biz_rules(cfg)["mail"]]
            till = _day(z["kill"] + KEEP, now)
            mail = (to, "Заклад %s видалено" % biz,
                    ["Заклад «%s» видалено. Сторінка й бот уже вимкнені." % biz,
                     "До %s його можна повністю відновити: увійдіть у кабінет і натисніть «Відновити заклад»." % till,
                     "Потім записи, клієнти й фото зітруться назавжди."], "Відкрити кабінет")
            msg = "Заклад видалено. Відновити можна до %s." % till
        elif do == "back":
            if not z.get("kill"):
                raise staff.No("Заклад і так працює.")
            z.pop("kill")
            msg = "Заклад відновлено. Сторінка й бот знову працюють."
        else:
            raise staff.No("Невідома дія.")
        kab._kv_put(conn, "zone", z)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    if mail and not _letters(clients, name, cfg, mail[0], mail[1], mail[2], link, mail[3]) and do == "hand":
        msg = "Лист не надіслався. Скажіть цій людині самі: увійти в кабінет, відкрити «Налаштування» і внизу натиснути «Прийняти»."
    return {"msg": msg}


# ─── база одним файлом Excel ───────────────────────────────────────────
_BAD = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _sheet(rows, widths):
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
           '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>']
    out += ['<col min="%d" max="%d" width="%d" customWidth="1"/>' % (i, i, w) for i, w in enumerate(widths, 1)]
    out.append("</cols><sheetData>")
    for n, row in enumerate(rows):
        out.append("<row>")
        for v in row:
            if isinstance(v, (int, float)):
                out.append("<c><v>%s</v></c>" % v)
            else:                             # завжди текст: формула з імені клієнта не запуститься
                out.append('<c t="inlineStr"%s><is><t xml:space="preserve">%s</t></is></c>'
                           % (' s="1"' if n == 0 else "", html.escape(_BAD.sub("", str(v or "")))))
        out.append("</row>")
    return "".join(out) + "</sheetData></worksheet>"


def dump(clients, name, cfg):
    """→ байти .xlsx: аркуші «Клієнти» і «Записи»."""
    cur, now = slots.biz_rules(cfg)["cur"], ""
    conn = kab.rw(clients, name)
    try:
        cl = [dict(r) for r in conn.execute("SELECT * FROM clients ORDER BY name")]
        bk = [dict(r) for r in conn.execute("SELECT * FROM bookings ORDER BY slot")]
    finally:
        conn.close()
    num = lambda s: int(re.sub(r"\D", "", str(s or "")) or 0)
    tel = lambda p: "+380" + kab.pkey(p) if kab.pkey(p) else str(p or "")
    when = lambda s: "%s.%s.%s" % (s[8:10], s[5:7], s[:4]) if s and len(s) >= 10 else ""
    now = datetime.now().isoformat()
    vis = {}
    for b in bk:
        if b["status"] == "new" and not b.get("miss") and b["slot"] < now:
            x = vis.setdefault(kab.pkey(b["phone"]), [0, 0, ""])
            x[0], x[1], x[2] = x[0] + 1, x[1] + num(b["price"]), when(b["slot"])
    a = [["Імʼя", "Телефон", "Telegram", "Instagram", "Візитів", "Залишив, " + cur, "Останній візит", "Уперше", "Нотатка"]]
    for c in cl:
        v = vis.get(c["phone"], [0, 0, ""])
        a.append([c["name"], tel(c["phone"]), "@" + c["username"] if c["username"] else "", "@" + c["ig"] if c["ig"] else "",
                  v[0], v[1], v[2], when(c["first_seen"]), c["note"]])
    b_ = [["Дата", "Час", "Клієнт", "Телефон", "Послуга", "Майстер", "Ціна, " + cur, "Передоплата, " + cur, "Оплачено", "Стан", "Оцінка", "Відгук", "Коментар"]]
    for b in bk:
        st = "скасовано" if b["status"] != "new" else "не прийшов" if b.get("miss") else "відбувся" if b["slot"] < now else "майбутній"
        b_.append([when(b["slot"]), b["slot"][11:16], b["name"], tel(b["phone"]), b["service"], b["master_name"], num(b["price"]),
                   b["deposit"] or 0, "так" if b["paid"] else "", st, b.get("rating") or "", b.get("rating_text"), b["comment"]])
    return xlsx([("Клієнти", a, (24, 17, 18, 18, 9, 13, 14, 12, 40)), ("Записи", b_, (12, 8, 24, 17, 26, 18, 10, 14, 10, 12, 8, 34, 34))])


def xlsx(sheets):
    """[(назва, рядки, ширини)] → байти .xlsx. Перший рядок — заголовок."""
    buf, ns, n = io.BytesIO(), "http://schemas.openxmlformats.org/", len(sheets)
    hd = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    rel = ns + "officeDocument/2006/relationships"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as x:
        parts = [("workbook.xml", "sheet.main"), ("styles.xml", "styles")] + [("worksheets/sheet%d.xml" % i, "worksheet") for i in range(1, n + 1)]
        x.writestr("[Content_Types].xml", hd + '<Types xmlns="%spackage/2006/content-types"><Default Extension="rels" ContentType='
                   '"application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>' % ns
                   + "".join('<Override PartName="/xl/%s" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.%s+xml"/>' % p
                             for p in parts) + "</Types>")
        x.writestr("_rels/.rels", hd + '<Relationships xmlns="%spackage/2006/relationships"><Relationship Id="rId1" Type="%s/officeDocument" '
                   'Target="xl/workbook.xml"/></Relationships>' % (ns, rel))
        x.writestr("xl/_rels/workbook.xml.rels", hd + '<Relationships xmlns="%spackage/2006/relationships">' % ns + "".join(
            '<Relationship Id="rId%d" Type="%s/%s" Target="%s"/>' % (i, rel, k, t) for i, k, t in
            [(i, "worksheet", "worksheets/sheet%d.xml" % i) for i in range(1, n + 1)] + [(n + 1, "styles", "styles.xml")]) + "</Relationships>")
        x.writestr("xl/workbook.xml", hd + '<workbook xmlns="%sspreadsheetml/2006/main" xmlns:r="%s"><sheets>' % (ns, rel) + "".join(
            '<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (s[0], i, i) for i, s in enumerate(sheets, 1)) + "</sheets></workbook>")
        x.writestr("xl/styles.xml", hd + '<styleSheet xmlns="%sspreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
                   '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill>'
                   '<patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
                   '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                   '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
                   '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>' % ns)
        for i, s in enumerate(sheets, 1):
            x.writestr("xl/worksheets/sheet%d.xml" % i, _sheet(s[1], s[2]))
    return buf.getvalue()


# ─── 30 днів минуло: стираємо дані назавжди ────────────────────────────
def purge(clients):
    """Раз на годину: заклади, видалені понад 30 днів тому. Лишаються тільки налаштування сервера (config.json)."""
    gone = []
    for name in sorted(os.listdir(clients)):
        path = kab.db_path(clients, name)
        if not os.path.isfile(path):
            continue
        try:
            conn = kab.rw(clients, name)
            try:
                z = kab._kv_get(conn, "zone") or {}
                if not z.get("kill") or z.get("wiped") or time.time() - z["kill"] < KEEP:
                    continue
                conn.commit()
                conn.execute("BEGIN IMMEDIATE")
                for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
                    conn.execute('DELETE FROM "%s"' % t)
                kab._kv_put(conn, "zone", {"kill": z["kill"], "wiped": 1})
                conn.commit()
                conn.execute("VACUUM")
            finally:
                conn.close()
            for d in ("media", "photos", "receipts"):
                shutil.rmtree(os.path.join(clients, name, d), ignore_errors=True)
            tgbot.wipe(clients, name)
            gone.append(name)
        except (sqlite3.Error, OSError) as e:
            print("zone:", name, e, flush=True)
    return gone


def loop(clients):
    while True:
        try:
            purge(clients)
        except Exception as e:
            print("zone:", e, flush=True)
        time.sleep(3600)
