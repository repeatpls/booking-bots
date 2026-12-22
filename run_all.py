#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Запускає ботів усіх клієнтів одразу і стежить, щоб вони не падали.

Структура:
    bot.py
    run_all.py
    clients/
        lezo/config.json       <- Барбершоп ЛЕЗО
        bronza/config.json     <- Салон Бронза
        ...

Запуск:   python run_all.py
Зупинка:  Ctrl+C — зупинить усіх разом.

Кожен клієнт працює окремим процесом. Якщо в одного щось зламається,
решта продовжать працювати, а впалого цей скрипт підніме сам.
Новий заклад або новий ключ бота з кабінету він підхоплює теж сам, без перезапуску.
"""

import hashlib
import os
import signal
import subprocess
import sys
import time
from datetime import datetime

import tgbot

HERE = os.path.dirname(os.path.abspath(__file__))
CLIENTS_DIR = os.path.join(HERE, "clients")
BOT = os.path.join(HERE, "bot.py")
RESTART_DELAY = 10          # секунд перед перезапуском
MAX_FAST_FAILS = 5          # скільки разів поспіль падає одразу — далі пробуємо рідше
LONG_DELAY = 300


def log(msg):
    print("%s  %s" % (datetime.now().strftime("%H:%M:%S"), msg), flush=True)


def find_clients():
    if not os.path.isdir(CLIENTS_DIR):
        sys.exit("Нема теки clients/. Створіть її та покладіть усередину\n"
                 "теку на кожного клієнта з файлом config.json.")
    out = []
    for name in sorted(os.listdir(CLIENTS_DIR)):
        path = os.path.join(CLIENTS_DIR, name)
        if os.path.isdir(path) and os.path.exists(os.path.join(path, "config.json")):
            out.append((name, path))
    return out


def start(path):
    return subprocess.Popen([sys.executable, BOT, path])


def stop(proc):
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
            proc.wait()


def key_of(name):
    """Відбиток ключа: змінився в кабінеті — бота перезапускаємо."""
    return hashlib.sha256(tgbot.token(CLIENTS_DIR, name).encode("utf-8")).hexdigest()


def main():
    clients = find_clients()
    if not clients:
        sys.exit("У теці clients/ нема жодного клієнта з config.json.")
    log("Клієнтів знайдено: %d — %s" % (len(clients), ", ".join(n for n, _ in clients)))
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))

    procs = {}      # name -> {p, key, fails, at, wait}
    try:
        while True:
            now, here = time.time(), dict(find_clients())
            for name in [n for n in procs if n not in here]:
                stop(procs.pop(name)["p"])
                log("%s прибрано" % name)
            for name, path in here.items():
                key, r = key_of(name), procs.get(name)
                if r is None:
                    procs[name] = {"p": start(path), "key": key, "fails": 0, "at": now, "wait": 0}
                    log("запущено %s" % name)
                    continue
                if r["key"] != key:
                    stop(r["p"])
                    r.update(p=start(path), key=key, fails=0, at=time.time(), wait=0)
                    log("%s: ключ змінено, бота перезапущено" % name)
                    continue
                if r["p"].poll() is None:
                    if now - r["at"] > 60:
                        r["fails"] = 0      # протримався хвилину — лічильник збиваємо
                    continue
                if not r["wait"]:           # щойно впав
                    r["fails"] = r["fails"] + 1 if now - r["at"] < 15 else 0
                    pause = RESTART_DELAY if r["fails"] < MAX_FAST_FAILS else LONG_DELAY
                    r["wait"] = now + pause
                    log("%s зупинився (код %s), перезапуск через %d с" % (name, r["p"].returncode, pause))
                elif now >= r["wait"]:
                    r.update(p=start(path), at=now, wait=0)
                    log("%s піднято" % name)
            time.sleep(2)
    except (KeyboardInterrupt, SystemExit):
        log("Зупиняю всіх...")
        for r in procs.values():
            if r["p"].poll() is None:
                r["p"].send_signal(signal.SIGTERM)
        for r in procs.values():
            stop(r["p"])
        log("Готово.")


if __name__ == "__main__":
    main()
