# -*- coding: utf-8 -*-
"""Правила розкладу: графіки, тривалість послуг, вільні години.

Цей модуль — єдине місце, де вирішується, коли майстер вільний.
Ним користуються і бот (коли пропонує години клієнту), і сторінка
розкладу. Якби кожен рахував сам, вони рано чи пізно розійшлись би,
і клієнт бачив би одні години, а майстер — інші.

Функції навмисно чисті: ніякої бази, ніяких глобальних змінних.
Усе потрібне передається аргументами.
"""
import sqlite3
import json
import os
import re
from datetime import datetime, timedelta


def masters_of(cfg):
    return cfg.get("masters") or []


def master_by_id(cfg, mid):
    for m in masters_of(cfg):
        if m.get("id") == mid:
            return m
    return None


def service_by_id(cfg, sid):
    for s in cfg.get("services", []):
        if s.get("id") == sid:
            return s
    return None


def step_minutes(cfg):
    return int(cfg.get("slot_minutes", 60))


def duration_of(cfg, sid, m=None):
    own = ((m or {}).get("_min") or {}).get(sid)      # у майстра може бути своя тривалість
    if own:
        return int(own)
    s = service_by_id(cfg, sid)
    if s and s.get("duration"):
        return int(s["duration"])
    return default_minutes(cfg)


def default_minutes(cfg):
    """Тривалість послуги, у якої її не вказано. Не залежить від кроку, вибраного в кабінеті."""
    return int(cfg.get("_dur0") or step_minutes(cfg))


# ─── графік із «Моє портфоліо» в кабінеті (settings «port» у базі закладу) ───
# Кожен день окремо; години обрізаються графіком закладу. Шлях до бази — cfg["_db"].
_PORT = {}


def _hm(x):
    x = float(x)
    return "%02d:%02d" % (int(x), int(round((x - int(x)) * 60)))


def _stamp(db):
    """Мітка змін бази. У режимі WAL нові записи спершу лежать у файлі -wal, тож дивимось на обидва."""
    out = []
    for p in (db, db + "-wal"):
        try:
            st = os.stat(p)
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def _saved(db):
    """Що збережено в кабінеті: {"port": …, "team": …, "rules": …}. Читаємо базу лише коли вона змінилась."""
    if not db:
        return {}
    mark = _stamp(db)
    if mark[0] is None:
        return {}
    hit = _PORT.get(db)
    if hit and hit[0] == mark:
        return hit[1]
    box = {}
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=5)
        try:
            for k, v in conn.execute("SELECT key, value FROM settings WHERE key IN ('port', 'team', 'rules', 'zone')"):
                box[k] = json.loads(v) if v else {}
            try:                             # зайнятий час із Google Календарів майстрів
                for w, day, a, b in conn.execute("SELECT who, d, a, b FROM gcal_busy"):
                    box.setdefault("gcal", {}).setdefault(w, {}).setdefault(day, []).append((a, b))
            except sqlite3.OperationalError:
                pass
        finally:
            conn.close()
    except Exception:
        return hit[1] if hit else {}         # база зайнята — беремо останнє відоме
    _PORT[db] = (mark, box)
    return box


def _port(db):
    return _saved(db).get("port") or {}


# ─── «Майстри і послуги» з кабінету (settings «team») поверх config.json ───
# cat — каталог послуг закладу; svc — що робить майстер, за скільки й почім;
# off — кого прибрали з майстрів; add — кого додали (власник теж може приймати).
def team_over(services, masters, team):
    """→ {"services", "masters", "_off"} або {}, якщо в кабінеті ще нічого не змінювали."""
    if not team or not team.get("cat"):
        return {}
    base = {s.get("id"): s for s in services or []}
    cat = [dict(base.get(c["id"], {}), id=c["id"], name=c["name"], duration=c["min"], price=c.get("price", ""))
           for c in team["cat"]]
    ids = {c["id"] for c in cat}
    on, off = [], []
    for m in list(masters or []) + [dict(a) for a in team.get("add") or []]:
        mid, m = m.get("id"), dict(m)
        mine = (team.get("svc") or {}).get(mid)
        if mine is not None:
            m["services"] = {k: v.get("price", "") for k, v in mine.items() if k in ids}
            m["_min"] = {k: int(v.get("min") or 0) for k, v in mine.items() if k in ids}
        m["_own"] = True                     # порожній список = не робить нічого (а не «все»)
        m.setdefault("services", {})
        (off if mid in (team.get("off") or []) else on).append(m)
    return {"services": cat, "masters": on, "_off": off}


class LiveCfg(dict):
    """config.json, у якому послуги, майстри, графік і правила завжди свіжі з кабінету — без перезапуску бота."""
    KEYS = frozenset(("services", "masters", "_off", "_rules", "_hours", "_dur0", "workdays", "work_start", "work_end",
                      "days_ahead", "free_days_ahead", "min_lead_minutes", "slot_minutes", "cancel_hours",
                      "gap_minutes", "step_mode", "max_active"))
    _hit = (None, {})

    def _live(self):
        box = _saved(dict.get(self, "_db"))
        if self._hit[0] is not box:
            live = team_over(dict.get(self, "services"), dict.get(self, "masters"), box.get("team"))
            live.update(rules_over(self, box.get("rules")))
            self._hit = (box, live)
        return self._hit[1]

    def get(self, k, d=None):
        if k in self.KEYS:
            live = self._live()
            if k in live:
                return live[k]
        return dict.get(self, k, d)

    def __getitem__(self, k):
        if k in self.KEYS:
            live = self._live()
            if k in live:
                return live[k]
        return dict.__getitem__(self, k)


def title(cfg, m):
    """Як показувати майстра клієнтам: «Як показувати імʼя» з портфоліо або його імʼя."""
    p = (_port(cfg.get("_db")).get("prof") or {}).get(m.get("name") or "") or {}
    return (p.get("disp") or "").strip() or m.get("name") or ""


def hidden(cfg, m):
    """Майстер вимкнув «Показувати мене клієнтам»."""
    if not m:
        return False
    return (_port(cfg.get("_db")).get("vis") or {}).get(m.get("name") or "") is False


def _min(t):
    return int(t[:2]) * 60 + int(t[3:5])


def biz_week(cfg):
    """7 днів закладу: None — вихідний, або (початок, кінець). У кожного дня можуть бути свої години."""
    own = cfg.get("_hours")
    if own:
        return own
    days = cfg.get("workdays", [0, 1, 2, 3, 4])
    span = (cfg.get("work_start", "09:00"), cfg.get("work_end", "19:00"))
    return [span if i in days else None for i in range(7)]


def week_of(cfg, m):
    """7 днів майстра: None — не працює, або (початок, кінець). Завжди всередині графіка закладу."""
    biz = biz_week(cfg)
    if not m:
        return biz
    s = (_port(cfg.get("_db")).get("mh") or {}).get(m.get("name") or "")
    mine = None
    if s:                                    # графік із «Моє портфоліо»
        try:
            mine = [(_hm(s["f"][i]), _hm(s["t"][i])) if s["d"][i] else None for i in range(7)]
        except (KeyError, IndexError, TypeError, ValueError):
            mine = None
    if mine is None:                         # графік із config.json; чого немає — як у закладу
        days = m.get("workdays", range(7))
        mine = [(m.get("work_start", "00:00"), m.get("work_end", "24:00")) if i in days else None for i in range(7)]
    out = []
    for b, x in zip(biz, mine):
        if b and x:
            x = (max(b[0], x[0]), min(b[1], x[1]))
        out.append(x if b and x and x[0] < x[1] else None)
    return out


def schedule_of(cfg, m):
    """Графік для підпису «Пн–Пт · 10:00—21:00»: дні, найраніший початок, найпізніший кінець, вихідні дати."""
    wk = week_of(cfg, m)
    on = [i for i, x in enumerate(wk) if x]
    off = set((m or {}).get("days_off", []))
    if not on:
        return ([], cfg.get("work_start", "09:00"), cfg.get("work_end", "19:00"), off)
    return (on, min(wk[i][0] for i in on), max(wk[i][1] for i in on), off)


# ─── «Налаштування → Графік закладу і правила запису» (settings «rules») поверх config.json ───
# days — 7 × [працює, з, до]; ahead — днів наперед; lead — за скільки хвилин запис закривається;
# cancel — за скільки годин клієнт ще скасовує сам; mode — fix (рівна сітка) або svc (одна за одною);
# step — крок сітки, хв; gap — перерва після візиту, хв; lim — скільки майбутніх записів тримає клієнт (0 — без меж).
CANCEL_H = 4


def rules_over(cfg, r):
    if not r:
        return {}
    wk = [(d[1], d[2]) if d[0] and d[1] < d[2] else None for d in r["days"]]
    on = [i for i in range(7) if wk[i]]
    out = {"_rules": r, "_hours": wk, "workdays": on, "_dur0": int(dict.get(cfg, "slot_minutes", 60)),
           "days_ahead": r["ahead"], "free_days_ahead": r["ahead"], "min_lead_minutes": r["lead"],
           "slot_minutes": r["step"], "cancel_hours": r["cancel"], "gap_minutes": r["gap"],
           "step_mode": r["mode"], "max_active": r["lim"]}
    if on:
        out["work_start"], out["work_end"] = min(wk[i][0] for i in on), max(wk[i][1] for i in on)
    return out


def rules_now(cfg):
    """Правила, що діють зараз, — для кабінету. Поки нічого не зберігали, це config.json."""
    r = cfg.get("_rules")
    if r:
        return dict(r, loy=loy_rules(cfg), pay=pay_rules(cfg), fb=fb_rules(cfg), rem=rem_rules(cfg), **biz_rules(cfg))
    a, b = cfg.get("work_start", "09:00"), cfg.get("work_end", "19:00")
    return {"days": [[1 if x else 0, a, b] for x in biz_week(cfg)],
            "ahead": int(cfg.get("free_days_ahead", cfg.get("days_ahead", 30))), "lead": lead_minutes(cfg),
            "cancel": cancel_hours(cfg), "mode": "fix", "step": step_minutes(cfg), "gap": 0, "lim": 0,
            "loy": loy_rules(cfg), "pay": pay_rules(cfg), "fb": fb_rules(cfg), "rem": rem_rules(cfg), **biz_rules(cfg)}


# ─── знижка постійним: сходинки «після N візитів — X %» (rules.loy) ───
def loy_rules(cfg):
    """{on, tiers: [[візитів, %], …]}. Поки в кабінеті не зберігали — одна знижка з config.json після першого візиту."""
    r = (cfg.get("_rules") or {}).get("loy")
    if r:
        return r
    try:
        pct = max(0, min(50, int((cfg.get("loyalty") or {}).get("repeat_discount", 10))))
    except (TypeError, ValueError):
        pct = 0
    return {"on": 1 if pct else 0, "tiers": [[1, pct]] if pct else []}


def loy_pct(cfg, visits):
    r = loy_rules(cfg)
    return max([p for n, p in r["tiers"] if visits >= n] or [0]) if r["on"] else 0


MISS_MAX = 2                                 # після стількох неявок за рік просимо передоплату завжди


def missed_of(conn, phone, now):
    """Скільки разів цей номер не прийшов за останній рік."""
    since = "%d%s" % (int(now[:4]) - 1, now[4:])
    return visits_of(conn, phone, now, miss=1, since=since)


def visits_of(conn, phone, now, miss=0, since=""):
    """Скільки візитів цього номера вже відбулося (без скасованих, майбутніх і неявок)."""
    key = re.sub(r"\D", "", str(phone or ""))[-9:]
    if len(key) < 9:
        return 0
    clean = "phone"
    for c in (" ", "-", "(", ")"):
        clean = "REPLACE(%s,'%s','')" % (clean, c)
    return conn.execute("SELECT COUNT(*) FROM bookings WHERE status='new' AND IFNULL(miss,0)=? AND slot < ? AND slot >= ? AND %s LIKE ?" % clean,
                        (miss, now, since, "%" + key)).fetchone()[0]


def cut_price(price, pct):
    """«700 ₴» і 10 → «630 ₴»; «від 6 500 ₴» → «від 5 850 ₴». Немає числа чи знижки — None."""
    txt = str(price or "")
    d = re.sub(r"\D", "", txt)
    if not pct or not d or not int(d):
        return None
    n = (int(d) * (100 - pct) + 50) // 100
    return txt[:re.search(r"\d", txt).start()] + "{:,}".format(n).replace(",", "\u00a0") + " ₴"


def loyal_price(cfg, conn, price, phone, now):
    """→ {"price", "discount", "price_full"} для нового запису цього номера."""
    pct = loy_pct(cfg, visits_of(conn, phone, now))
    cut = cut_price(price, pct)
    return {"price": cut, "discount": pct, "price_full": price} if cut else \
           {"price": price, "discount": 0, "price_full": ""}


# ─── передоплата (rules.pay): з кого, скільки і куди ───
# pre — off | new | all; kind — fix | pct; card / fop / tov — способи: {on, …реквізити}.
PAY_HOURS = 2                                # стільки тримаємо запис без оплати
PAY_NAMES = {"card": "Карта", "fop": "ФОП", "tov": "ТОВ"}


def pay_rules(cfg):
    """Поки в кабінеті не зберігали — те, що в config.json (payment)."""
    r = (cfg.get("_rules") or {}).get("pay")
    if r:
        return r
    c = cfg.get("payment") or {}
    dep = c.get("deposit") or {}
    pct = dep.get("type") == "percent"

    def n(v, d):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return d
    card = str(c.get("card") or "").strip() if (c.get("mode") or "off") != "off" else ""
    return {"pre": "all" if card else "off", "kind": "pct" if pct else "fix",
            "fix": n(dep.get("amount"), 0) or 200, "pct": n(dep.get("value"), 30) or 30,
            "card": {"on": 1 if card else 0, "num": card, "name": str(c.get("card_holder") or "")},
            "fop": {"on": 0, "name": "", "code": "", "iban": "", "purp": ""},
            "tov": {"on": 0, "name": "", "code": "", "iban": "", "purp": ""}}


def pay_ways(cfg):
    """Реквізити для клієнта: [{t, main, lines: [[назва, значення], …]}]."""
    p, out = pay_rules(cfg), []
    if p["card"]["on"]:
        out.append({"t": "Карта", "main": p["card"]["num"], "lines": [["Отримувач", p["card"]["name"]]]})
    for k, code in (("fop", "ІПН"), ("tov", "ЄДРПОУ")):
        w = p[k]
        if w["on"]:
            out.append({"t": PAY_NAMES[k], "main": w["iban"],
                        "lines": [["Отримувач", w["name"]], [code, w["code"]], ["Призначення", w["purp"]]]})
    return out


def deposit_of(cfg, price, visits, missed=0):
    """Передоплата за правилом закладу, грн. 0 — не беремо. Хто двічі не прийшов — платить наперед завжди."""
    p, d = pay_rules(cfg), re.sub(r"\D", "", str(price or ""))
    full = int(d) if d else 0
    if not pay_ways(cfg) or (missed < MISS_MAX and (p["pre"] == "off" or (p["pre"] == "new" and visits))):
        return 0
    if p["kind"] == "pct":
        return (full * p["pct"] + 50) // 100
    return min(p["fix"], full) if d else p["fix"]


def pay_deadline(now_dt, slot):
    """До коли тримаємо неоплачений запис: 2 години, але не довше ніж за пів години до візиту."""
    till = now_dt + timedelta(hours=PAY_HOURS)
    try:
        s = datetime.fromisoformat(slot)
        if s.tzinfo is None and now_dt.tzinfo:
            s = s.replace(tzinfo=now_dt.tzinfo)
        till = min(till, max(s - timedelta(minutes=30), now_dt + timedelta(minutes=15)))
    except (TypeError, ValueError):
        pass
    return till.isoformat(timespec="minutes")


def fb_rules(cfg):
    """Оцінка після візиту: {on, min} — через скільки хвилин після закінчення бот питає клієнта."""
    r = (cfg.get("_rules") or {}).get("fb")
    return r or {"on": 1 if (cfg.get("feedback") or {}).get("enabled") else 0, "min": 30}


CURS = ("₴", "$", "€")


def biz_rules(cfg):
    """Валюта, пошта бізнесу, що дозволено адміністраторам; keep — чи додавати до виручки утримані передоплати."""
    r = cfg.get("_rules") or {}
    return {"cur": r.get("cur") or CURS[0], "mail": r.get("mail") or "", "adm": dict({"int": 0, "pay": 0, "stat": 0}, **(r.get("adm") or {})),
            "keep": 1 if r.get("keep") else 0}


def zone(cfg):
    """«Обережна зона»: stop — запис призупинено; kill — коли видалили заклад (час); own — головний власник; hand — кому передають."""
    return _saved(cfg.get("_db")).get("zone") or {}


def rem_rules(cfg):
    """Нагадування клієнту: {on, h: [[увімкнено, годин до візиту], [увімкнено, годин]]}."""
    r = (cfg.get("_rules") or {}).get("rem")
    return r or {"on": 1 if (cfg.get("reminders") or {}).get("enabled", True) else 0, "h": [[1, 24], [1, 2]]}


NIGHT, MORNING, EVENING = 21, 9, 20          # з 21:00 до 9:00 клієнтів не будимо; нічні нагадування йдуть о 20:00


def remind_at(slot, hours):
    """Коли надіслати нагадування за hours до візиту. Нічне — напередодні о 20:00 (або о 9:00, якщо до візиту ще далеко)."""
    t = slot - timedelta(hours=hours)
    if t.hour < MORNING:
        day = t.replace(hour=MORNING, minute=0)
        if slot - day >= timedelta(hours=4):
            return day
        return (t - timedelta(days=1)).replace(hour=EVENING, minute=0)
    return t.replace(hour=EVENING, minute=0) if t.hour >= NIGHT else t


def lead_minutes(cfg):
    return int(cfg.get("min_lead_minutes", 90))


def cancel_hours(cfg):
    return int(cfg.get("cancel_hours", CANCEL_H))


def busy_of(rows, cfg, skip=None):
    """Зайнятий час: {майстер: {день: [(з, до), …]}} у хвилинах від півночі.

    Саме проміжки, а не клітинки сітки: крок запису можна змінити будь-коли,
    і старі записи все одно мають лишатися зайнятими.
    """
    dur0, out = default_minutes(cfg), {}
    for r in rows:
        if skip and r["id"] == skip:
            continue
        s = r["slot"] or ""
        try:
            a = int(s[11:13]) * 60 + int(s[14:16])
        except ValueError:
            continue
        out.setdefault(r["master_id"] or "", {}).setdefault(s[:10], []).append((a, a + int(r["minutes"] or dur0)))
    for w, days in (_saved(cfg.get("_db")).get("gcal") or {}).items():       # справи з Google Календаря майстра
        for day, got in days.items():
            out.setdefault(w, {}).setdefault(day, []).extend(got)
    return out


def starts(a, end, dur, busy, step, gap, chain):
    """Вільні початки між a і end (хвилини). chain — «за послугою»: одна година впритул за іншою."""
    out = []
    while a + dur <= end:
        hit = 0
        for x, y in busy:
            if a < y + gap and a + dur + gap > x and y > hit:
                hit = y
        if not hit:
            out.append(a)
        a = (hit + gap if hit else a + dur + gap) if chain else a + step
    return out


def free_times(cfg, iso_date, master, sid, busy, now_dt, tzinfo=None, lead=None, dur=None):
    """Вільні початки для послуги sid у цього майстра на вказану дату: [(iso, «12:30»)].

    busy — зайняте цього майстра з busy_of: {день: [(з, до)]}.
    now_dt — поточний час; усе, що раніше за нього плюс запас, не пропонуємо.
    lead — запас у хвилинах; для працівників 0: вони записують, коли треба.
    """
    if iso_date in ((master or {}).get("days_off") or []):
        return []
    day = datetime.fromisoformat(iso_date)
    span = week_of(cfg, master)[day.weekday()]
    if not span:
        return []
    first = now_dt + timedelta(minutes=lead_minutes(cfg) if lead is None else lead)
    fd = first.strftime("%Y-%m-%d")
    if iso_date < fd:
        return []
    after = first.hour * 60 + first.minute if iso_date == fd else -1
    got = starts(_min(span[0]), _min(span[1]), int(dur or duration_of(cfg, sid, master)),
                 (busy or {}).get(iso_date) or (), max(5, step_minutes(cfg)),
                 int(cfg.get("gap_minutes") or 0), cfg.get("step_mode") == "svc")
    if tzinfo:
        day = day.replace(tzinfo=tzinfo)
    return [(day.replace(hour=m // 60, minute=m % 60).isoformat(timespec="minutes"), "%02d:%02d" % (m // 60, m % 60))
            for m in got if m > after]
