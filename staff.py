# -*- coding: utf-8 -*-
"""Працівники й вхід у кабінет за поштою.

Кожен працівник — рядок у таблиці staff бази свого закладу. Увійти можна двома шляхами:
  1) власник надсилає лист із посиланням: одноразове, діє 3 дні;
  2) сторінка /<заклад>/vkhid (або спільна /vkhid): пошта → код із 6 цифр (10 хвилин, 5 спроб).
Ключі й коди в базі лежать лише у вигляді хешів. Права ролей перевіряє сервер (web.py),
а не сторінка.
"""
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime

import kab
import mailer

INV_TTL = 3 * 86400               # посилання з листа
CODE_TTL = 10 * 60                # код
CODE_TRIES = 5
MAIL_RE = re.compile(r"^[a-z0-9._%+'-]{1,64}@(?:[a-z0-9-]{1,63}\.)+[a-z]{2,24}$")
TOK_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
ROLES = ("owner", "admin", "master")
BOSS = kab.BOSS["id"]
NAMES = {"owner": ("співвласник", "співвласниця"), "admin": ("адміністратор", "адміністраторка"),
         "master": ("майстер", "майстриня")}
LOCK = threading.Lock()


class No(ValueError):
    """Відмова з поясненням для людини."""


def role_name(p):
    if p["id"] == BOSS:
        return "власник"
    return NAMES[p["role"]][1 if p["sex"] == "ж" else 0]


def mail_ok(m):
    m = str(m or "").strip().lower()
    return m if len(m) <= 120 and ".." not in m and MAIL_RE.match(m) else ""


def _h(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def _rw(clients, name):
    return kab.rw(clients, name)          # таблиці staff і staff_inv створює kab.ensure


def _masters(cfg):
    return (cfg.get("masters") or []) + (cfg.get("_off") or [])


def top_id(conn):
    """Головний власник: його не можна видалити. Спершу це той, хто відкрив заклад; після передачі — новий."""
    return (kab._kv_get(conn, "zone") or {}).get("own") or BOSS


def get(conn, cfg, sid, make=False):
    """Рядок працівника (dict) або None. Власник і майстри з налаштувань існують і без рядка."""
    r = conn.execute("SELECT * FROM staff WHERE id=? AND gone=0", (sid,)).fetchone()
    if r:
        return dict(r)
    if sid == BOSS and conn.execute("SELECT 1 FROM staff WHERE id=? AND gone>0", (BOSS,)).fetchone():
        return None                          # заклад передали, а попереднього власника прибрали
    if sid == BOSS:
        base = {"id": BOSS, "name": kab.BOSS["name"], "role": "owner"}
    else:
        m = next((m for m in cfg.get("masters") or [] if m.get("id") == sid), None)
        if not m:
            return None
        base = {"id": sid, "name": m.get("name") or "", "role": "master"}
    p = dict(base, email="", phone="", sex="ч", created=time.time(), inv_at=0, seen_at=0, gone=0)
    if make:
        conn.execute("INSERT OR REPLACE INTO staff(id, name, role, created) VALUES(?,?,?,?)",
                     (p["id"], p["name"], p["role"], p["created"]))
    return p


def state(p):
    if p["seen_at"]:
        return "active"
    return "invited" if p["inv_at"] else "none"


def _ago(ts, now):
    """Коли це було: «сьогодні», «вчора», «12 грудня» — за годинником закладу."""
    d = datetime.fromtimestamp(ts, now.tzinfo)
    n = (now.date() - d.date()).days
    mon = ("січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня",
           "жовтня", "листопада", "грудня")
    return "сьогодні" if n <= 0 else "вчора" if n == 1 else "%d %s" % (d.day, mon[d.month - 1])


def people(conn, cfg, now, me=""):
    """Список для «Працівники і доступи»."""
    out, seen = [], set()
    rows = [get(conn, cfg, BOSS)] + [dict(r) for r in conn.execute(
        "SELECT * FROM staff WHERE gone=0 AND id<>? ORDER BY CASE role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END, created",
        (BOSS,))]
    ids = {p["id"] for p in rows}
    rows += [get(conn, cfg, m["id"]) for m in cfg.get("masters") or [] if m.get("id") not in ids]
    for p in rows:
        if not p or p["id"] in seen:
            continue
        seen.add(p["id"])
        st, t = state(p), time.time()
        if st == "active":
            w = "зараз у системі" if p["id"] == me or t - p["seen_at"] < 600 else \
                ("була " if p["sex"] == "ж" else "був ") + _ago(p["seen_at"], now)
        elif st == "invited":
            w = ("посилання застаріло — надішліть ще раз" if t - p["inv_at"] > INV_TTL
                 else "посилання надіслано " + _ago(p["inv_at"], now))
        else:
            w = "посилання ще не надсилали"
        out.append({"id": p["id"], "name": p["name"], "mail": p["email"], "phone": p["phone"], "sex": p["sex"],
                    "role": p["role"], "st": st, "seen": w, "sent": _ago(p["inv_at"], now) if p["inv_at"] else ""})
    return out


# ─── сесії ─────────────────────────────────────────────────────────────
def who(clients, name, cfg, sid):
    """Хто зайшов: {"id", "role", "name", …} або None. Роль щоразу з бази: змінили чи видалили — діє одразу."""
    if not sid or not TOK_RE.match(sid) or not os.path.isfile(kab.db_path(clients, name)):
        return None
    conn = _rw(clients, name)
    try:
        r = conn.execute("SELECT uid, created, staff, as_role FROM web_sess WHERE sid=?", (sid,)).fetchone()
        if not r or time.time() - r["created"] > kab.SESS_TTL:
            return None
        # старі входи через бота: лишаємо тільки власнику
        st = r["staff"] or (BOSS if r["uid"] and r["uid"] in (cfg.get("admin_ids") or []) else "")
        p = get(conn, cfg, st) if st else None
        if not p or (p["role"] != "owner" and (kab._kv_get(conn, "zone") or {}).get("kill")):
            return None
        if time.time() - p["seen_at"] > 300:
            get(conn, cfg, st, make=True)
            conn.execute("UPDATE staff SET seen_at=? WHERE id=?", (time.time(), st))
            conn.commit()
        return _as(conn, cfg, p, r["as_role"]) if r["as_role"] and p["role"] == "owner" else p
    finally:
        conn.close()


def _as(conn, cfg, p, role):
    """Демо-заклад: власник дивиться кабінет очима адміністратора чи майстра. Прав стає лише менше, ніж у власника."""
    if role == "master":
        m = next((m for m in cfg.get("masters") or [] if m.get("id") != BOSS), None)
        q = get(conn, cfg, m["id"]) if m else None
        return dict(q, role="master", _own=p["id"]) if q else p
    r = conn.execute("SELECT * FROM staff WHERE role='admin' AND gone=0 ORDER BY created").fetchone()
    return dict(dict(r) if r else dict(p, name="Адміністратор"), role="admin", _own=p["id"])


def look_as(clients, name, sid, role):
    """Перемкнути вигляд у цій сесії: owner — повернутись до себе."""
    conn = _rw(clients, name)
    try:
        conn.execute("UPDATE web_sess SET as_role=? WHERE sid=?", (role if role in ("admin", "master") else None, sid))
        conn.commit()
    finally:
        conn.close()


def _kick(conn, sid, keep=""):
    conn.execute("DELETE FROM web_sess WHERE staff=? AND sid<>?", (sid, keep or ""))
    conn.execute("DELETE FROM web_login WHERE staff=?", (sid,))
    conn.execute("DELETE FROM staff_inv WHERE staff=?", (sid,))


def _invite(conn, sid):
    """Нове посилання; попередні більше не діють."""
    tok = secrets.token_urlsafe(32)
    conn.execute("DELETE FROM staff_inv WHERE staff=?", (sid,))
    conn.execute("INSERT INTO staff_inv(h, staff, created) VALUES(?,?,?)", (_h(tok), sid, time.time()))
    return tok


def peek(clients, name, cfg, tok):
    """Сторінка з листа: кого вітаємо. Нічого не витрачає — поштові сервіси самі відкривають посилання."""
    if not tok or not TOK_RE.match(tok) or not os.path.isfile(kab.db_path(clients, name)):
        return None
    conn = _rw(clients, name)
    try:
        r = conn.execute("SELECT * FROM staff_inv WHERE h=?", (_h(tok),)).fetchone()
        if not r or r["used"] or time.time() - r["created"] > INV_TTL:
            return None
        return get(conn, cfg, r["staff"])
    finally:
        conn.close()


def enter(clients, name, cfg, tok):
    """Кнопка «Увійти» на сторінці з листа → ключ сесії або None."""
    p = peek(clients, name, cfg, tok)
    if not p:
        return None
    conn = _rw(clients, name)
    try:
        if conn.execute("UPDATE staff_inv SET used=1 WHERE h=? AND used=0", (_h(tok),)).rowcount != 1:
            return None
        get(conn, cfg, p["id"], make=True)
        sid = secrets.token_urlsafe(32)
        conn.execute("INSERT INTO web_sess(sid, uid, created, staff) VALUES(?,0,?,?)", (sid, time.time(), p["id"]))
        conn.execute("UPDATE staff SET seen_at=? WHERE id=?", (time.time(), p["id"]))
        conn.commit()
        return sid
    finally:
        conn.close()


# ─── зміни в «Працівники і доступи» ────────────────────────────────────
def _norm(s):
    return " ".join(str(s or "").split()).casefold()


def _first(s):
    return str(s or "").split(" ")[0].casefold()


def _team(conn, cfg):
    return kab._kv_get(conn, "team") or kab.team_first(cfg)


def _be_master(conn, cfg, p, fresh=False):
    """Людина з роллю «майстер» зʼявляється в «Майстри і послуги»."""
    t, sid = _team(conn, cfg), p["id"]
    if sid in t["off"]:
        t["off"].remove(sid)
    elif not any(m.get("id") == sid for m in _masters(cfg)):
        t["add"].append({"id": sid, "name": p["name"]})
        t["svc"].setdefault(sid, {})
        if fresh:                             # клієнти побачать, коли людина (або власник) увімкне показ
            port = kab._kv_get(conn, "port") or {}
            port.setdefault("vis", {})[p["name"]] = False
            kab._kv_put(conn, "port", port)
    else:
        return
    kab._kv_put(conn, "team", t)


def change(clients, name, cfg, me, d, now, keep):
    """Одна дія власника чи адміністратора. → {"msg", "rows"?, "mail": (працівник, ключ)?}"""
    do, now_iso = str(d.get("do") or ""), now.isoformat(timespec="minutes")
    if me["role"] == "master" and not (do == "mail" and d.get("id") == me["id"]):
        raise No("Це може зробити власник або адміністратор.")
    conn = _rw(clients, name)
    try:
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        if do == "add":
            out = _add(conn, cfg, me, d)
        else:
            p = get(conn, cfg, str(d.get("id") or ""), make=True)
            if not p:
                raise No("Цього працівника вже немає в списку. Оновіть сторінку.")
            mine, top = p["id"] == me["id"], p["role"] == "owner"
            if top and not mine and (me["role"] != "owner" or (state(p) == "active" and do != "resend")):
                raise No("Співвласника може змінити лише він сам." if me["role"] == "owner"
                         else "Співвласників може змінювати лише власник.")
            if do == "mail":
                m = mail_ok(d.get("mail"))
                if not m:
                    raise No("Перевірте пошту — має бути як name@example.com")
                _free_mail(conn, m, p["id"])
                if m == p["email"]:
                    out = {"msg": "Пошта та сама — нічого не змінилось."}
                else:
                    _kick(conn, p["id"], keep if mine else "")
                    conn.execute("UPDATE staff SET email=?, inv_at=0, seen_at=? WHERE id=?",
                                 (m, p["seen_at"] if mine else 0, p["id"]))
                    out = {"msg": "Пошту збережено. Тепер можна входити за кодом на " + m + "." if mine else
                           "Пошту збережено. Тепер надішліть посилання для входу."}
            elif do == "resend":
                if not p["email"]:
                    raise No("Спершу впишіть пошту цієї людини.")
                if time.time() - p["inv_at"] < 30:
                    raise No("Лист щойно надіслано. Зачекайте пів хвилини.")
                out = {"mail": (p, _invite(conn, p["id"]))}
                conn.execute("UPDATE staff SET inv_at=? WHERE id=?", (time.time(), p["id"]))
            elif do == "link":                    # власник надсилає сам (Telegram, Viber): без листа
                if time.time() - p["inv_at"] < 2:
                    raise No("Посилання щойно створено. Зачекайте секунду.")
                out = {"link": _invite(conn, p["id"]),
                       "msg": "Посилання скопійовано. Надішліть його в Telegram чи Viber — воно спрацює один раз і діє 3 дні. "
                              "Попереднє посилання вже не діє."}
                conn.execute("UPDATE staff SET inv_at=? WHERE id=?", (time.time(), p["id"]))
            elif do == "role":
                r = str(d.get("role") or "")
                if mine or p["id"] == top_id(conn):
                    raise No("Свою роль змінити не можна.")
                if r not in ROLES or (r == "owner" and me["role"] != "owner"):
                    raise No("Таку роль може дати лише власник.")
                conn.execute("UPDATE staff SET role=? WHERE id=?", (r, p["id"]))
                p["role"] = r
                if r == "master":
                    _be_master(conn, cfg, p)
                out = {"msg": p["name"] + " тепер " + role_name(p) + "."}
            elif do == "del":
                if mine or p["id"] == top_id(conn):
                    raise No("Себе видалити не можна.")
                _kick(conn, p["id"])
                conn.execute("UPDATE staff SET gone=?, email='' WHERE id=?", (time.time(), p["id"]))
                out = {"msg": p["name"] + ": доступ закрито."}
                if any(m.get("id") == p["id"] for m in cfg.get("masters") or []):
                    rows = kab._future(conn, now_iso, "master_id = ?", p["id"])
                    if rows:                      # доступ закрито одразу, але клієнтів не губимо
                        out = {"rows": rows[:20], "msg": p["name"] + ": доступ закрито. Але є майбутні записи (%d), тому "
                               "майстер ще в «Майстри і послуги». Перенесіть або скасуйте їх і приберіть його там." % len(rows)}
                    else:
                        t = _team(conn, cfg)
                        t["off"].append(p["id"])
                        kab._kv_put(conn, "team", t)
            else:
                raise No("Невідома дія.")
        conn.commit()
        return out
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _free_mail(conn, m, sid):
    r = conn.execute("SELECT name FROM staff WHERE email=? AND gone=0 AND id<>?", (m, sid)).fetchone()
    if r:
        raise No("Ця пошта вже вказана в іншого працівника: %s." % r["name"])


def _add(conn, cfg, me, d):
    nm = " ".join(str(d.get("name") or "").split())[:60]
    m, role = mail_ok(d.get("mail")), str(d.get("role") or "")
    ph = re.sub(r"\D", "", str(d.get("phone") or ""))[-9:]
    if len(nm) < 2 or re.search(r"[<>\"\\]", nm):
        raise No("Впишіть імʼя.")
    if not m:
        raise No("Перевірте пошту — має бути як name@example.com")
    if ph and len(ph) < 9:
        raise No("Перевірте телефон або залиште поле порожнім.")
    if role not in ROLES or (role == "owner" and me["role"] != "owner"):
        raise No("Таку роль може дати лише власник.")
    _free_mail(conn, m, "")
    live = [dict(r) for r in conn.execute("SELECT id, name FROM staff WHERE gone=0")]
    ids = {p["id"] for p in live}
    if _norm(nm) == _norm(kab.BOSS["name"]) or any(_norm(p["name"]) == _norm(nm) for p in live) or \
            any(_norm(x.get("name")) == _norm(nm) for x in cfg.get("masters") or [] if x.get("id") not in ids):
        raise No("%s уже є в списку. Якщо це та сама людина — додайте їй пошту в списку, якщо інша — допишіть прізвище." % nm)
    old = next((x for x in cfg.get("_off") or [] if _norm(x.get("name")) == _norm(nm)), None)
    if old:                                       # колишній майстер повертається: та сама картка й історія
        sid, nm = old["id"], old["name"]
    else:
        sid = "s" + secrets.token_hex(5)
        # однакові перші імена: сторінки скорочують імʼя до першого слова, тож другого «Олега» не ділимо
        if any(_first(x["name"]) == _first(nm) for x in live + [{"name": y.get("name")} for y in _masters(cfg)]):
            nm = nm.replace(" ", "\u00a0")
    p = {"id": sid, "name": nm, "email": m, "phone": ph, "sex": "ж" if d.get("sex") == "ж" else "ч", "role": role}
    conn.execute("INSERT OR REPLACE INTO staff(id, name, email, phone, sex, role, created, inv_at, seen_at, gone)"
                 " VALUES(?,?,?,?,?,?,?,?,0,0)", (sid, nm, m, ph, p["sex"], role, time.time(), time.time()))
    if role == "master":
        _be_master(conn, cfg, p, fresh=not old)
    return {"mail": (p, _invite(conn, sid)), "added": True}


# ─── листи ─────────────────────────────────────────────────────────────
def _page(inner):
    return ('<!doctype html><html lang="uk"><body style="margin:0;background:#EEF1EF;padding:24px 12px;'
            'font-family:Arial,Helvetica,sans-serif;color:#16201B"><table role="presentation" width="100%%" cellpadding="0" '
            'cellspacing="0"><tr><td align="center"><table role="presentation" width="100%%" cellpadding="0" cellspacing="0" '
            'style="max-width:520px;background:#FFFFFF;border-radius:14px"><tr><td style="padding:28px 26px">%s</td></tr>'
            '</table></td></tr></table></body></html>' % inner)


def send_invite(p, biz, place, tok, base, name, look=("#1E3D31", "#FFFFFF", 2)):
    url = "%s/%s/vkhid?k=%s" % (base, name, tok)
    e, login = html.escape, "%s/%s/vkhid" % (base, name)
    head = "%s, вас додали в кабінет" % p["name"].replace("\u00a0", " ").split(" ")[0]
    if p["id"] == BOSS:
        head = "Ваше посилання для входу"
    text = ("%s\n\nЗаклад: %s\nВаша роль: %s\n\nУвійти в кабінет (спрацює один раз, діє 3 дні):\n%s\n\n"
            "З іншого телефона чи компʼютера: %s — введіть цю пошту, і ми надішлемо код.\n"
            "Не чекали цього листа? Просто нічого не натискайте.\n") % (head, biz, role_name(p), url, login)
    # без картинки й без чужої назви у відправника: такі листи Gmail мовчки не доставляє (перевірено 22.12)
    top = ('<div style="font-size:18px;font-weight:bold">%s</div><div style="font-size:13px;color:#55625B">%s</div>'
           % (e(biz), e(place)))
    body = _page(top + '<div style="font-size:21px;font-weight:bold;line-height:1.3;margin-top:18px">%s</div>'
                 '<p style="font-size:15px;line-height:1.55;color:#38443E;margin:9px 0 18px">Ваша роль — %s. Натисніть кнопку, щоб '
                 'увійти. Пароль не потрібен.</p>'
                 '<a href="%s" style="display:inline-block;background:%s;color:%s;text-decoration:none;font-size:15px;'
                 'font-weight:bold;padding:15px 34px;border-radius:%dpx">Увійти в кабінет</a>'
                 '<p style="font-size:13px;color:#38443E;margin:12px 0 0">Кнопка спрацює один раз і діє 3 дні.</p>'
                 '<p style="font-size:13px;line-height:1.55;color:#55625B;margin:16px 0 0;padding-top:14px;border-top:1px solid #E1E6E3">'
                 'З іншого телефона чи компʼютера заходьте тут: <a href="%s" style="color:#7A5C12">%s</a> — введіть цю пошту, '
                 'і ми надішлемо код.<br>Не чекали цього листа? Просто не натискайте кнопку.</p>'
                 % (e(head), e(role_name(p)), e(url), look[0], look[1], look[2], e(login), e(login.split("//")[-1])))
    return mailer.send(p["email"], "Ваш вхід у кабінет " + biz, text, body)


def send_code(to, code):
    text = ("Ваш код для входу: %s\n\nВведіть його на сторінці входу. Код діє 10 хвилин.\n"
            "Нікому не передавайте цей код. Якщо ви не входили в кабінет, нічого робити не треба.\n" % code)
    body = _page('<div style="font-size:21px;font-weight:bold">Ваш код для входу</div>'
                 '<div style="font-size:34px;font-weight:bold;letter-spacing:7px;margin-top:16px">%s</div>'
                 '<p style="font-size:15px;line-height:1.55;color:#38443E;margin:12px 0 0">Введіть його на сторінці входу. '
                 'Код діє 10 хвилин.</p><p style="font-size:13px;line-height:1.55;color:#55625B;margin:16px 0 0;padding-top:14px;'
                 'border-top:1px solid #E1E6E3">Нікому не передавайте цей код. Якщо ви не входили в кабінет, нічого робити не треба.</p>'
                 % code)
    return mailer.send(to, "%s — код для входу" % code, text, body)


# ─── вхід за кодом: одна сторінка на всі заклади ───────────────────────
def _auth(here):
    conn = sqlite3.connect(os.path.join(here, "auth.db"), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE IF NOT EXISTS codes(email TEXT PRIMARY KEY, h TEXT, created REAL, tries INTEGER)")
    conn.execute("CREATE TABLE IF NOT EXISTS hits(k TEXT, at REAL)")
    return conn


def _hit(conn, k, most, window):
    """Лічильник спроб: False — забагато."""
    t = time.time()
    conn.execute("DELETE FROM hits WHERE at < ?", (t - 86400,))
    n = conn.execute("SELECT COUNT(*) FROM hits WHERE k=? AND at>?", (k, t - window)).fetchone()[0]
    if n >= most:
        return False
    conn.execute("INSERT INTO hits(k, at) VALUES(?,?)", (k, t))
    return True


def mail_quota(here):
    """Gmail дозволяє 500 листів на день — тримаємось нижче."""
    with LOCK:
        conn = _auth(here)
        try:
            ok = _hit(conn, "mail", 400, 86400)
            conn.commit()
            return ok
        finally:
            conn.close()


def find(clients, email, cfg_of):
    """Усі заклади, де ця пошта додана: [(заклад, cfg, працівник)]."""
    out = []
    for name in sorted(os.listdir(clients)):
        if not os.path.isfile(kab.db_path(clients, name)):
            continue
        cfg = cfg_of(name)
        if not cfg:
            continue
        conn = _rw(clients, name)
        try:
            r = conn.execute("SELECT * FROM staff WHERE email=? AND gone=0", (email,)).fetchone()
            if r:
                out.append((name, cfg, dict(r)))
        finally:
            conn.close()
    return out


def code_start(here, clients, email, ip, cfg_of):
    m = mail_ok(email)
    if not m:
        raise No("Перевірте пошту — має бути як name@example.com")
    if not mailer.ready():
        raise No("Вхід за поштою ще не підключено на сервері.")
    code = "%06d" % secrets.randbelow(1000000)
    with LOCK:
        conn = _auth(here)
        try:
            if not _hit(conn, "ip:" + ip, 15, 900) or not _hit(conn, "to:" + m, 8, 3600):
                conn.commit()
                raise No("Забагато запитів. Спробуйте трохи пізніше.")
            conn.commit()
            if not find(clients, m, cfg_of):       # перебір пошт стримує ліміт запитів вище
                raise No("Цієї пошти немає в жодному кабінеті. Перевірте, чи немає помилки, або попросіть власника закладу додати вас.")
            r = conn.execute("SELECT created FROM codes WHERE email=?", (m,)).fetchone()
            if r and time.time() - r["created"] < 30:
                conn.commit()
                raise No("Код щойно надіслано. Зачекайте пів хвилини.")
            conn.execute("INSERT OR REPLACE INTO codes(email, h, created, tries) VALUES(?,?,?,0)",
                         (m, _h(m + code), time.time()))
            conn.commit()
        finally:
            conn.close()

    def work():                                    # окремо: щоб сторінка не чекала на пошту
        try:
            if mail_quota(here):
                send_code(m, code)
        except Exception as e:
            print("code mail:", type(e).__name__, str(e)[:200], flush=True)
    threading.Thread(target=work, daemon=True).start()


def code_check(here, clients, email, code, ip, cfg_of):
    """→ список закладів із ключами входу або No(...)."""
    m, code = mail_ok(email), re.sub(r"\D", "", str(code or ""))
    if not m or len(code) != 6:
        raise No("Введіть усі 6 цифр із листа.")
    with LOCK:
        conn = _auth(here)
        try:
            if not _hit(conn, "try:" + ip, 40, 900):
                conn.commit()
                raise No("Забагато спроб. Спробуйте за 15 хвилин.")
            r = conn.execute("SELECT * FROM codes WHERE email=?", (m,)).fetchone()
            if not r or time.time() - r["created"] > CODE_TTL:
                conn.commit()
                raise No("Код застарів. Надішліть новий.")
            if r["tries"] >= CODE_TRIES:
                conn.commit()
                raise No("Забагато спроб. Надішліть новий код.")
            if not hmac.compare_digest(r["h"], _h(m + code)):
                conn.execute("UPDATE codes SET tries=tries+1 WHERE email=?", (m,))
                conn.commit()
                left = CODE_TRIES - r["tries"] - 1
                raise No("Код не підходить. Лишилось спроб: %d." % left if left else
                         "Забагато спроб. Надішліть новий код.")
            conn.execute("DELETE FROM codes WHERE email=?", (m,))
            conn.commit()
        finally:
            conn.close()
    out = []
    for name, cfg, p in find(clients, m, cfg_of):
        out.append((name, cfg, p, kab.new_login(clients, name, 0, p["id"])))
    if not out:
        raise No("Цю пошту більше не додано в жоден кабінет.")
    return out


# ─── особистий вигляд кабінету ───
FNT = re.compile(r"^[A-Za-z0-9 ,'_-]{3,60}$")


def look(clients, name, cfg, me):
    """Що людина вибрала; None — як сторінка закладу."""
    conn = _rw(clients, name)
    try:
        return json.loads((get(conn, cfg, me["id"]) or {}).get("look") or "null")
    except ValueError:
        return None
    finally:
        conn.close()


def look_save(clients, name, cfg, me, d, themes):
    if d is not None:
        ok = isinstance(d, dict) and d.get("th") in themes and re.match(r"^(#[0-9A-Fa-f]{6})?$", str(d.get("acc") or "")) \
            and isinstance(d.get("rad"), int) and 0 <= d["rad"] <= 999 and FNT.match(str(d.get("fnt") or "")) and d.get("dense") in ("norm", "tight")
        if not ok:
            raise No("Такого вигляду немає.")
        d = {k: d.get(k) or ("" if k == "acc" else 0) for k in ("th", "acc", "rad", "fnt", "dense")}
    conn = _rw(clients, name)
    try:
        p = get(conn, cfg, me["id"], make=True)
        conn.execute("UPDATE staff SET look=? WHERE id=?", (json.dumps(d) if d else "", p["id"]))
        conn.commit()
    finally:
        conn.close()


# ─── особисті сповіщення в Telegram: кожен працівник підключає свій чат сам ───
NTF = ("new", "cancel", "move", "pay", "low", "day")
TG_TTL = 3600                     # посилання на бота діє годину


def ntf_kinds(p, cfg):
    """Що ця людина може отримувати: майстер — лише про свої записи; ранковий список — тим, хто приймає клієнтів."""
    out = ["new", "cancel", "move"] + ([] if p["role"] == "master" else ["pay", "low"])
    return out + (["day"] if any(m.get("id") == p["id"] for m in cfg.get("masters") or []) else [])


def ntf(clients, name, cfg, me, body, bot):
    """Екран «Сповіщення»: state — стан, link — посилання на бота, off — відключити, set — що надсилати."""
    conn = _rw(clients, name)
    try:
        p = get(conn, cfg, me["id"], make=True)
        what, link = body.get("do"), ""
        if what == "link":
            if not bot:
                raise No("У закладу ще немає бота. Його підключають у «Налаштуваннях», блок «Telegram».")
            code = secrets.token_urlsafe(15)
            conn.execute("UPDATE staff SET tg_code=? WHERE id=?", ("%s|%d" % (_h(code), time.time()), p["id"]))
            link = "https://t.me/%s?start=s-%s" % (bot, code)
        elif what == "off":
            conn.execute("UPDATE staff SET tg_chat=0, tg_name='', tg_code='' WHERE id=?", (p["id"],))
        elif what == "set":
            if body.get("k") not in NTF:
                raise No("Немає такого сповіщення.")
            off = set((p.get("ntf") or "").split()) - {body["k"]}
            conn.execute("UPDATE staff SET ntf=? WHERE id=?",
                         (" ".join(sorted(off if body.get("on") else off | {body["k"]})), p["id"]))
        conn.commit()
        p = get(conn, cfg, me["id"])
        off = (p.get("ntf") or "").split()
        return {"on": bool(p.get("tg_chat") and bot), "nick": p.get("tg_name") or "", "link": link, "bot": bot or "",
                "set": [[k, 0 if k in off else 1] for k in ntf_kinds(p, cfg)]}
    finally:
        conn.close()


def tg_join(conn, code, chat_id, nick):
    """Працівник натиснув «Почати» за посиланням із кабінету. → рядок працівника або None."""
    r = conn.execute("SELECT * FROM staff WHERE gone=0 AND tg_code LIKE ?", (_h(code) + "|%",)).fetchone()
    if not r or time.time() - float(r["tg_code"].split("|")[1]) > TG_TTL:
        return None
    conn.execute("UPDATE staff SET tg_chat=?, tg_name=?, tg_code='' WHERE id=?", (chat_id, nick, r["id"]))
    return dict(r)
