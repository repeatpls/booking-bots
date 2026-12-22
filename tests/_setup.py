# -*- coding: utf-8 -*-
"""Спільне для тестів: копія коду в тимчасовій теці й приклад налаштувань."""
import glob
import json
import os
import shutil
import tempfile

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # корінь репозиторію


def code(dst):
    """Скопіювати всі модулі й сторінки: тест працює з копією, а не з робочою текою."""
    for f in glob.glob(os.path.join(SRC, "*.py")) + glob.glob(os.path.join(SRC, "*.html")):
        shutil.copy(f, dst)


def example(kind=""):
    """Налаштування з прикладу: барбершоп із трьома майстрами або шаблон іншого закладу."""
    name = os.path.join("templates", kind + ".json") if kind else "config.example.json"
    with open(os.path.join(SRC, name), encoding="utf-8") as f:
        return json.load(f)


def receipt(msg):
    """Замість завантаження файла з Telegram: справжня маленька картинка на диску."""
    from PIL import Image
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    Image.new("RGB", (400, 700), "#7788aa").save(path)
    return path
