# -*- coding: utf-8 -*-
"""«Статистика» кабінету: візити за період для екрана й Excel. Майстрові — лише його записи."""
import re

import kab
import slots
import zone

DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SRC = ("Сторінка закладу", "Telegram-бот", "Записали вручну")
ST = ("відбувся", "не прийшов", "скасовано")


def may(cfg, me):
    return me["role"] in ("owner", "master") or bool(slots.biz_rules(cfg)["adm"].get("stat"))


def visits(clients, name, cfg, me, a, b, now):
    """Візити з a по b, які вже відбулися, не відбулися або скасовані. Майбутні й ті, що тривають, не рахуємо."""
    if not DAY.match(a or "") or not DAY.match(b or ""):
        raise ValueError("bad range")
    conn = kab.rw(clients, name)
    try:
        num = lambda s: int(re.sub(r"\D", "", str(s or "")) or 0)
        # перший візит клієнта в заклад — за весь час, а не лише за цей період
        first = {}
        for p, s in conn.execute("SELECT phone, MIN(slot) FROM bookings WHERE status='new' AND IFNULL(miss,0)=0 GROUP BY phone"):
            k = kab.pkey(p)
            if k and s < first.get(k, "9"):
                first[k] = s
        got = conn.execute("SELECT * FROM bookings WHERE slot >= ? AND slot < ?%s ORDER BY slot"
                           % (" AND master_id=?" if me["role"] == "master" else ""),
                           (a, b + "T99") + ((me["id"],) if me["role"] == "master" else ())).fetchall()
    finally:
        conn.close()
    out, nm = [], now.strftime("%Y-%m-%dT%H:%M")
    for r in got:
        s = r["slot"]
        t, mins = int(s[11:13]) * 60 + int(s[14:16]), int(r["minutes"] or 60)
        gone = r["status"] != "new"
        if not gone and (s[:10] > nm[:10] or (s[:10] == nm[:10] and t + mins > now.hour * 60 + now.minute)):
            continue
        st = 2 if gone else 1 if r["miss"] else 0
        dep = r["deposit"] or 0
        k = kab.pkey(r["phone"])
        out.append({"d": s[:10], "t": t, "n": mins, "id": r["master_id"] or "", "m": r["master_name"] or "", "sn": r["service"] or "—",
                    "price": num(r["price"]), "st": st, "nw": 1 if st == 0 and k and first.get(k) == s else 0,
                    "src": 0 if r["source"] == "сайт" else 1 if not r["source"] and (r["chat_id"] or 0) > 0 else 2,
                    "r": r["rating"] or 0, "dep": dep if r["paid"] and (st == 1 or (st == 2 and r["refund"] == 4)) else 0,
                    "_name": r["name"], "_paid": dep if r["paid"] else 0})
    return out


def screen(clients, name, cfg, me, a, b, now):
    rows = [{k: v for k, v in r.items() if k[0] != "_"} for r in visits(clients, name, cfg, me, a, b, now)]
    cap = []
    for m in cfg.get("masters") or []:
        if me["role"] == "master" and m.get("id") != me["id"]:
            continue
        cap.append({"id": m.get("id"), "full": m.get("name") or "",
                    "wk": [[slots._min(x[0]), slots._min(x[1])] if x else None for x in slots.week_of(cfg, m)]})
    return {"rows": rows, "cap": cap, "keep": slots.biz_rules(cfg)["keep"]}


def book(clients, name, cfg, me, a, b, now):
    """Той самий період файлом Excel."""
    rows, br = visits(clients, name, cfg, me, a, b, now), slots.biz_rules(cfg)
    cur, done = br["cur"], [r for r in rows if r["st"] == 0]
    d = lambda s: "%s.%s.%s" % (s[8:], s[5:7], s[:4])
    kept, total = sum(r["dep"] for r in rows), sum(r["price"] for r in done)
    rate = [r["r"] for r in done if r["r"]]
    top = [["Показник", "Значення"], ["Період", d(a) + " – " + d(b)], ["Візитів відбулося", len(done)],
           ["Виручка, " + cur, total + (kept if br["keep"] else 0)], ["Середній чек, " + cur, round(total / len(done)) if done else 0],
           ["Нових клієнтів", sum(r["nw"] for r in done)], ["Не прийшли", sum(r["st"] == 1 for r in rows)],
           ["Скасовано", sum(r["st"] == 2 for r in rows)], ["Утримано передоплат, " + cur, kept],
           ["Утримані передоплати у виручці", "так" if br["keep"] else "ні"],
           ["Середня оцінка", round(sum(rate) / len(rate), 1) if rate else "—"]]

    def by(key):
        g = {}
        for r in done:
            x = g.setdefault(r[key] or "—", [0, 0])
            x[0], x[1] = x[0] + 1, x[1] + r["price"]
        return [[k, v[0], v[1], round(v[1] / v[0])] for k, v in sorted(g.items(), key=lambda z: -z[1][1])]
    head = ["Візитів", "Виручка, " + cur, "Середній чек, " + cur]
    lst = [["Дата", "Час", "Клієнт", "Послуга", "Майстер", "Сума, " + cur, "З них передоплата, " + cur, "Стан", "Звідки", "Оцінка"]]
    lst += [[d(r["d"]), "%02d:%02d" % divmod(r["t"], 60), r["_name"], r["sn"], r["m"], r["price"], r["_paid"], ST[r["st"]], SRC[r["src"]], r["r"] or ""]
            for r in rows]
    return zone.xlsx([("Підсумок", top, (34, 24)), ("Майстри", [["Майстер"] + head] + by("m"), (26, 10, 14, 18)),
                      ("Послуги", [["Послуга"] + head] + by("sn"), (30, 10, 14, 18)), ("Візити", lst, (12, 8, 24, 26, 20, 11, 20, 13, 18, 8))])
