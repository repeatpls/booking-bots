"""Фото й відео сторінки закладу: прийом, перевірка, стиснення.

Фото: будь-яке JPG/PNG/WEBP/HEIC-як-JPEG до 15 МБ → три розміри WEBP
(400, 1200, 2400 px по ширині, не більше оригіналу), поворот з телефона
виправляється, службові дані (EXIF, геомітка) прибираються.
Відео: до 60 с і 50 МБ → MP4 (H.264, до 720p, звук AAC), старт без
повного завантаження (faststart) + кадр-обкладинка WEBP.

Файли лежать у clients/<заклад>/media/ під випадковими іменами й
віддаються з довгим кешем: імʼя ніколи не повторюється.
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading

try:
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 60_000_000          # захист від «бомб» розміром 100000×100000
except ImportError:                              # на сервері ще не встановили
    Image = None

PHOTO_MAX = 15 * 1024 * 1024
LOGO_MAX = 2 * 1024 * 1024
VIDEO_MAX = 50 * 1024 * 1024
VIDEO_SEC = 60
SIZES = (("s", 400), ("m", 1200), ("l", 2400))
KINDS = {"logo", "hero", "detail", "gal", "work"}
NAME_RE = re.compile(r"^[a-f0-9]{16}(-[sml])?\.(webp|mp4)$|^[a-f0-9]{16}-poster\.webp$")
_jobs = {}                                       # id відео -> стан перекодування
_lock = threading.Lock()


def media_dir(clients, name):
    d = os.path.join(clients, name, "media")
    os.makedirs(d, exist_ok=True)
    return d


def can_photo():
    return Image is not None


def can_video():
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def save_photo(clients, name, raw_path, kind):
    """Оригінал → WEBP-розміри. Повертає опис або кидає ValueError з поясненням для людини."""
    if Image is None:
        raise ValueError("На сервері ще не встановлена обробка фото.")
    size = os.path.getsize(raw_path)
    if size > (LOGO_MAX if kind == "logo" else PHOTO_MAX):
        raise ValueError("Файл завеликий: логотип — до 2 МБ, фото — до 15 МБ.")
    try:
        with Image.open(raw_path) as im:
            im.verify()                          # битий файл або не картинка
        im = Image.open(raw_path)
        if im.format not in ("JPEG", "PNG", "WEBP", "MPO"):
            raise ValueError("Підходять JPG, PNG або WEBP.")
        im = ImageOps.exif_transpose(im)         # фото з телефона — правильною стороною
    except ValueError:
        raise
    except Exception:
        raise ValueError("Не вдалося прочитати фото. Спробуйте інший файл.")
    keep_alpha = kind == "logo" and im.mode in ("RGBA", "LA", "P")
    im = im.convert("RGBA" if keep_alpha else "RGB")
    w, h = im.size
    if w < 200 or h < 200:
        raise ValueError("Фото замале: потрібно щонайменше 200 px по меншій стороні.")
    mid = secrets.token_hex(8)
    d = media_dir(clients, name)
    out = {"id": mid, "type": "photo", "w": w, "h": h, "src": {}}
    sizes = (("s", 256), ("m", 512)) if kind == "logo" else SIZES
    last = None
    for key, width in sizes:
        tw = min(width, w)
        if last == tw:                           # оригінал менший — більші розміри не множимо
            out["src"][key] = out["src"][prev]
            continue
        th = max(1, round(h * tw / w))
        im2 = im if tw == w else im.resize((tw, th), Image.LANCZOS)
        fn = "%s-%s.webp" % (mid, key)
        im2.save(os.path.join(d, fn), "WEBP", quality=82, method=5)  # без EXIF: дані камери й геомітка не зберігаються
        out["src"][key] = fn
        last, prev = tw, key
    return out


def _probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                       capture_output=True, timeout=30)
    if r.returncode != 0:
        raise ValueError("Не вдалося прочитати відео. Спробуйте інший файл.")
    info = json.loads(r.stdout or b"{}")
    vs = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    if not vs:
        raise ValueError("У файлі немає відео.")
    dur = float((info.get("format") or {}).get("duration") or vs[0].get("duration") or 0)
    return dur, vs[0]


def start_video(clients, name, raw_path):
    """Перевірка й запуск перекодування у фоні. Повертає опис зі статусом «готується»."""
    if not can_video():
        raise ValueError("На сервері ще не встановлена обробка відео.")
    if os.path.getsize(raw_path) > VIDEO_MAX:
        raise ValueError("Відео завелике: до 50 МБ.")
    dur, v = _probe(raw_path)
    if dur > VIDEO_SEC + 0.5:
        raise ValueError("Відео задовге: до 1 хвилини.")
    mid = secrets.token_hex(8)
    d = media_dir(clients, name)
    keep = os.path.join(d, "." + mid + ".src")
    shutil.move(raw_path, keep)
    with _lock:
        _jobs[mid] = {"id": mid, "type": "video", "state": "work", "dur": round(dur, 1)}
    threading.Thread(target=_encode, args=(d, mid, keep), daemon=True).start()
    return dict(_jobs[mid])


def _encode(d, mid, src):
    out, poster = os.path.join(d, mid + ".mp4"), os.path.join(d, mid + "-poster.webp")
    tmp = out + ".part"
    try:
        # до 720 px по меншій стороні, без збільшення; H.264 + AAC; moov на початку — грає одразу
        vf = "scale='if(gt(iw,ih),-2,min(720,iw))':'if(gt(iw,ih),min(720,ih),-2)'"
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-map", "0:v:0", "-map", "0:a:0?",
                            "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                            "-profile:v", "high", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                            "-movflags", "+faststart", "-map_metadata", "-1", "-f", "mp4", tmp],
                           capture_output=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode("utf-8", "replace")[-300:])
        os.replace(tmp, out)
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "0.5", "-i", out, "-frames:v", "1",
                            "-vf", "scale='min(720,iw)':-2", poster + ".png"], capture_output=True, timeout=60)
        if r.returncode == 0 and Image is not None:
            Image.open(poster + ".png").convert("RGB").save(poster, "WEBP", quality=76, method=5)
        st = {"state": "ready", "src": mid + ".mp4", "poster": (mid + "-poster.webp") if os.path.exists(poster) else ""}
    except Exception as e:
        st = {"state": "error", "error": "Не вдалося обробити відео. Спробуйте інший файл."}
        print("video", mid, e)
    finally:
        for p in (src, tmp, poster + ".png"):
            try:
                os.remove(p)
            except OSError:
                pass
    with _lock:
        _jobs[mid].update(st)


def job(mid):
    with _lock:
        j = _jobs.get(mid)
        return dict(j) if j else None


REC_MAX = 10 * 1024 * 1024
REC_RE = re.compile(r"^[a-f0-9]{24}\.(jpg|pdf)$")


def rec_path(clients, name, fn):
    """Квитанції лежать окремо від фото сторінки: їх віддає лише кабінет — власнику й адміністратору."""
    return os.path.join(clients, name, "receipts", fn) if REC_RE.match(fn or "") else ""


def save_receipt(clients, name, raw_path):
    """Скрін (JPG, PNG, WEBP) або PDF → імʼя файлу. Картинку перезберігаємо: без геомітки й зайвого всередині."""
    if os.path.getsize(raw_path) > REC_MAX:
        raise ValueError("Файл завеликий: до 10 МБ.")
    d = os.path.join(clients, name, "receipts")
    os.makedirs(d, exist_ok=True)
    with open(raw_path, "rb") as f:
        head = f.read(1024)
    if head.lstrip()[:5] == b"%PDF-":
        fn = secrets.token_hex(12) + ".pdf"
        shutil.copyfile(raw_path, os.path.join(d, fn))
        return fn
    if Image is None:
        raise ValueError("Надішліть, будь ласка, PDF.")
    try:
        im = Image.open(raw_path)
        if im.format not in ("JPEG", "PNG", "WEBP", "MPO"):
            raise ValueError
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception:
        raise ValueError("Підходить фото, скрін (JPG, PNG) або PDF.")
    im.thumbnail((2000, 4000))
    fn = secrets.token_hex(12) + ".jpg"
    im.save(os.path.join(d, fn), "JPEG", quality=85, optimize=True)
    return fn


def receive(rfile, length, limit):
    """Тіло запиту → тимчасовий файл (частинами, без читання всього в памʼять)."""
    if length <= 0:
        raise ValueError("Порожній файл.")
    if length > limit:
        raise ValueError("Файл завеликий.")
    fd, path = tempfile.mkstemp(prefix="up-")
    left = length
    with os.fdopen(fd, "wb") as f:
        while left > 0:
            chunk = rfile.read(min(left, 1 << 20))
            if not chunk:
                break
            f.write(chunk)
            left -= len(chunk)
    if left:
        os.remove(path)
        raise ValueError("Файл прийшов не повністю. Спробуйте ще раз.")
    return path
