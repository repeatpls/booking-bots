# Збирає site.html з дизайну закладу на полотні (.dc.html): ті самі стилі, розмітка й логіка,
# лише без рамки полотна. Рушій — runtime.js; справжні дані — adapter.js.
import re, sys, json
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
for tg in ("table", "thead", "tbody", "tr", "td", "th"):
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
                            "Натисніть кнопку — бот надішле нагадування перед візитом, а запис можна буде перенести чи скасувати.")
    css += "\n/* на сайті поки без кабінету клієнта й листів */\n.cnfnext .nxt2,.mailrem,.vp .t-ask{display:none !important}\n"
runtime = open(__file__.replace("build_page.py", "runtime.js"), encoding="utf-8").read()
adapter = open(ADAPTER, encoding="utf-8").read() if ADAPTER else ""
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
html,body{margin:0;min-height:100%%}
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
""" % (css, markup, runtime, script, adapter)
open(OUT, "w", encoding="utf-8").write(html)
print("ok", len(html))
