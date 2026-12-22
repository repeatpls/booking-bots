# Збирає site.html з дизайну закладу на полотні (.dc.html): ті самі стилі, розмітка й логіка,
# лише без рамки полотна. Рушій — runtime.js; справжні дані — adapter.js.
import json, re, sys, json
SRC, OUT, ADAPTER = sys.argv[1], sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else "")
t = open(SRC, encoding="utf-8").read()
css = t[t.index("<helmet>") + 8:t.index("</helmet>")]
css = re.sub(r"</?style>", "", css)
css = re.sub(r"@font-face\{[^}]*/_blob/[^}]*\}\s*", "", css)          # шрифти полотна недоступні поза ним
x = t[t.index("<x-dc>") + 6:t.index("</x-dc>")]
x = x[x.index("</helmet>") + 9:]
k = x.index('<div class="frame"')
# збалансований div від .frame
depth, i = 0, k
for m in re.finditer(r"<div\b|</div>", x[k:]):
    depth += 1 if m.group(0) == "<div" else -1
    if depth == 0:
        end = k + m.end(); break
markup = x[k:end]
script = t[t.index("data-dc-script"):]
script = script[script.index(">") + 1:script.index("</script>")]
IMG = {"cada78102277e6446906568256cdd7ca": "hero.webp", "4e188dfe8aea30c8ed07af8ac4744bfa": "detail.webp",
       "59a3ca7bdaddd4be7997415fb0cb2737": "tg.png", "4a319a35d02fb903ee09a592fbf25840": "applepay.png",
       "ba19598ccb17717ae2c6c7bbb25906a4": "gpay.png"}
def img(s):
    for h, f in IMG.items():
        s = s.replace("/_blob/" + h, "img/site/" + f)
    return s
markup, script = img(markup), img(script)
# таблиці: парсер HTML виносить <sc-for> з <tbody>, тож у шаблоні вони під іменем x-*
markup = re.sub(r"(<img\b[^>]*>)", r"\1</img>", markup)      # інакше все, що після значка, стає його вмістом і не видно
for tg in ("table", "thead", "tbody", "tr", "td", "th", "img"):
    markup = re.sub(r"<(/?)%s\b" % tg, r"<\1x-%s" % tg, markup)
if ADAPTER:
    # точки підключення справжніх даних
    for a, b in (("var DAYABBR = ", "__A.biz(BIZSET);\nvar DAYABBR = "),
                 ("var SHIFT = {};", "M = __A.masters(M);\nvar SHIFT = {};"),
                 ("class Component extends DCLogic", "__A.after();\nclass Component extends DCLogic")):
        assert script.count(a) == 1, a
        script = script.replace(a, b)
    markup = markup.replace("Запис №148.", "Запис №{{recNo}}.")
    markup = markup.replace("З акаунтом ваші записи й історія зберігаються, а наступного разу досить двох дотиків.",
                            "{{remLead}}")
    css += "\n/* на сайті поки без кабінету клієнта й листів */\n.cnfnext .nxt2,.mailrem{display:none !important}\n"
    # фото з кабінету: три розміри, браузер бере потрібний
    n = 0; BASECSS = {}
    for cls, key, sizes in (("hero", "hero", "100vw"), ("pcOnly", "detail", "(min-width: 900px) 40vw, 100vw")):
        pat = r'<x-img class="%s" src="img/site/%s\.webp"([^>]*?) style="([^"]*)"' % (cls, key)
        m = re.search(pat, markup)
        BASECSS[key] = m.group(2) if m else ""
        markup, k = re.subn(pat, lambda m: '<x-img class="%s" src="{{%sSrc}}" srcset="{{%sSet}}" sizes="%s"%s style="{{%sImgCss}}"'
                            % (cls, key, key, sizes, m.group(1), key), markup)
        n += k
    assert n == 2, ("photos", n)
    # завантажений логотип — замість знака з дизайну (у шапці й підвалі)
    for size in ("27", "24"):
        pat = r'(<sc-if value="\{\{hasLogo\}\}" hint-placeholder-val="\{\{true\}\}">)(<svg width="%s")' % size
        markup, k = re.subn(pat, r'<sc-if value="{{logoImgOn}}" hint-placeholder-val="{{false}}"><x-img src="{{logoImg}}" alt="" '
                            r'style="width:%spx;height:%spx;object-fit:contain;flex:none"></x-img></sc-if>\1\2' % (size, size), markup)
        assert k == 1, ("logo", size, k)
runtime = open(__file__.replace("build_page.py", "runtime.js"), encoding="utf-8").read()
adapter = open(ADAPTER, encoding="utf-8").read() if ADAPTER else ""
if ADAPTER:
    adapter = "window.__IMGCSS = %s;\n" % json.dumps(BASECSS) + adapter
FIXEL = "".join("@font-face{font-family:'Fixel Text';font-weight:%d;font-display:swap;src:url(https://cdn.jsdelivr.net/gh/MacPaw/Fixel@514fd02ea7d70668ed3dd09fb2674ba6f70d61ee/fonts/webfonts/FixelText-%s.woff2) format('woff2')}" % (w, n)
                for w, n in ((400, "Regular"), (500, "Medium"), (600, "SemiBold"), (700, "Bold")))
html = """<!doctype html>
<html lang="uk">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Запис онлайн</title>
<meta name="description" content="Онлайн-запис: оберіть послугу, майстра й вільний час.">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<style>
%s
%s
html,body{margin:0;min-height:100%%}
/* смуга прокрутки завжди має місце — сторінка не зсувається, коли вона зʼявляється чи зникає */
html{overflow-y:scroll;scrollbar-gutter:stable}
.galg img{cursor:pointer}
/* обкладинка «Без обкладинки» */
.vp.home.nocov>.t-hero{display:none !important}
.vp.home.nocov>.herocard{margin-top:0 !important;max-width:none !important;flex:1 1 auto !important;padding-left:0}
#app>.frame{width:100%%;min-height:100vh}
</style>
</head>
<body>
<div id="app"></div>
<template id="tpl">%s</template>
<script>%s</script>
<script type="text/plain" id="logic">%s</script>
<script>%s</script>
</body>
</html>
""" % (FIXEL, css, markup, runtime, script, adapter)
open(OUT, "w", encoding="utf-8").write(html)
print("ok", len(html))
