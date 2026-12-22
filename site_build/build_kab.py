# Збирає kabinet.html з дизайну кабінету на полотні (Prototyp-kabinet.dc.html):
# ті самі стилі, розмітка й логіка; без макета пристрою. Справжні дані — kab_adapter.js.
import re, sys
SRC, OUT, ADAPTER = sys.argv[1], sys.argv[2], sys.argv[3]
here = __file__.rsplit("/", 1)[0]
t = open(SRC, encoding="utf-8").read()
css = t[t.index("<helmet>") + 8:t.index("</helmet>")]
css = re.sub(r"</?style>", "", css)
css = re.sub(r"@font-face\{[^}]*/_blob/[^}]*\}\s*", "", css)
x = t[t.index("<x-dc>") + 6:t.index("</x-dc>")]
x = x[x.index("</helmet>") + 9:]


def balanced(s, k):
    depth = 0
    for m in re.finditer(r"<div\b|</div>", s[k:]):
        depth += 1 if m.group(0) == "<div" else -1
        if depth == 0:
            return s[k:k + m.end()]
    raise SystemExit("unbalanced")


markup = balanced(x, x.index('<div class="win"'))
script = t[t.index("data-dc-script"):]
script = script[script.index(">") + 1:script.index("</script>")]
IMG = {"cada78102277e6446906568256cdd7ca": "hero.webp", "4e188dfe8aea30c8ed07af8ac4744bfa": "detail.webp",
       "59a3ca7bdaddd4be7997415fb0cb2737": "tg.png"}
for h, f in IMG.items():
    markup = markup.replace("/_blob/" + h, "img/site/" + f)
    script = script.replace("/_blob/" + h, "img/site/" + f)
markup = re.sub(r"(<img\b[^>]*>)", r"\1</img>", markup)      # інакше все, що після значка, стає його вмістом і не видно
for tg in ("table", "thead", "tbody", "tr", "td", "th", "img"):
    markup = re.sub(r"<(/?)%s\b" % tg, r"<\1x-%s" % tg, markup)


def sub1(s, a, b, regex=False):
    n = len(re.findall(a, s)) if regex else s.count(a)
    assert n == 1, (a[:60], n)
    return re.sub(a, lambda m: b, s) if regex else s.replace(a, b)


# ── логіка: точки підключення справжніх даних
script = sub1(script, 'var ROLE = "owner";   // owner | admin | master', "var ROLE = __A.role();")
script = sub1(script, "class Component extends DCLogic", "__A.data();\nclass Component extends DCLogic")
script = sub1(script, r"var MSCHED = \{[\s\S]*?\} \};", "var MSCHED = __A.msched(rep);", regex=True)
script = sub1(script, "return { name: it[0], go: me.go(it[1]),", "return { name: it[0] + __A.soon(it[1]), go: me.go(it[1]),")
script = sub1(script, 'name: nget("name", "ЛЕЗО"),', 'name: nget("name", __A.bizName("ЛЕЗО")),')
script = sub1(script, "state: x.st, badge: badge(x.b) };",
              "state: x.st, badge: badge(x.b), id: x.id, d: x.d, t: x.t };")
script = sub1(script, "v.nSave = function () {\n      if (!nReady) return;",
              "v.nSave = function () {\n      if (!nReady) return;\n"
              "      if (__A.live) { __A.add({ day: nDay, time: nf.t, name: nMode === \"new\" ? String(nf.name || \"\").trim() : picked.name,"
              " phone: nMode === \"new\" ? \"+380\" + nPh.d : picked.phone, svc: svcPicked.name, m: mShort,"
              " com: String(nf.com || \"\").trim(), dep: depOn ? depN : 0, paid: depOn && !!nf.paid, price: priceN === autoP ? null : priceN }); return; }")
script = sub1(script, "v.qzSave = function () {\n      if (!qReady) return;",
              "v.qzSave = function () {\n      if (!qReady) return;\n"
              "      if (__A.live) { __A.add({ day: qDay, time: QZ.t, name: qPerson ? qPerson.name : qq.replace(/^@/, \"\"),"
              " phone: qPerson ? qPerson.phone : \"\", svc: qS.name, m: String(qM.name).split(\" \")[0], com: \"з директу\", qz: 1 }); return; }")

script = sub1(script, "return { name: dispOf(t.name) + (own ? \" · це ви\" : \"\"),", "return { _nm: t.name, name: dispOf(t.name) + (own ? \" · це ви\" : \"\"),")
markup = sub1(markup, "УЛЮБЛЕНІ КЛІЄНТИ", "УЛЮБЛЕНІ КЛІЄНТИ · СКОРО")
# «Мої роботи» і фото профілю — справжні файли
script = sub1(script, "    var avaWho = other ? ed.name : WHO.name;", "    var avaWho = other ? ed.name : WHO.name;\n    v._avaWho = avaWho;")
script = sub1(script, "    var wWho = other ? ed.name : WHO.name;", "    var wWho = other ? ed.name : WHO.name;\n    v._wWho = wWho;")
script = sub1(script, "    var wAdd = function (kind) {\n      return function () {\n        if (wList.length >= WMAX) { me.setState({ dd: null }); return; }",
              "    var wAdd = function (kind) {\n      return function () {\n        if (wList.length >= WMAX) { me.setState({ dd: null }); return; }\n"
              "        if (__A.live) { me.setState({ dd: null }); __A.addWork(kind, wWho); return; }")
script = sub1(script, "    var avaMake = function (src) {\n      return function () {",
              "    var avaMake = function (src) {\n      return function () {\n        if (__A.live) { me.setState({ dd: null }); __A.addAva(src, avaWho); return; }")
markup = sub1(markup, " · сьогодні {{todayN}}, вільних годин 3", " · сьогодні {{todayN}}")
script = sub1(script, "    v.pNoteSave = function () {\n      if (!pnDirty) return;",
              "    v.pNoteSave = function () {\n      if (!pnDirty) return;\n      if (__A.live) { __A.note(pid0, pnDraft.trim()); return; }")
script = sub1(script, '(pnBase ? "Олена, 12 грудня" : "Ще порожньо")', '(pnBase ? __A.noteMeta(pid0) : "Ще порожньо")')
script = sub1(script, "    var kMake = function (then) {",
              "    var kMake = function (then) {\n      if (__A.live) { __A.newClient({ name: kName, phone: \"+380\" + nPh.d,"
              " tg: String(nf.tg || \"\").trim(), ig: String(nf.ig || \"\").trim(), note: String(nf.note || \"\").trim(),"
              " sex: nf.sex || \"ч\", then: then }); return; }")
# «Оплати»: лише те, що справді оплачено або чекає передоплати (майбутній візит — ще не оплата)
script = sub1(script, ".filter(function (x) { return x.b !== 2; }).slice(0, 3)",
              ".filter(function (x) { return x.b !== 2 && (x.end || x.st === \"оплачено\" || x.b === 1); }).slice(0, 3)")
# фото сторінки — на сервер (три розміри WEBP), а не в браузер
script = sub1(script, "      var read = function (file, minW, done) {\n        if (!file) return;",
              "      var read = function (file, minW, done) {\n        if (!file) return;\n"
              "        if (__A.live) { __A.upPhoto(file, minW, done, function (m) { me.setState({ fmsg: m }); }); return; }")
script = script.replace("оновлено — клієнти вже бачать його на сторінці.", "оновлено. Клієнти побачать після «Опублікувати».")
# галерея — до 12 фото
for a_, b_ in (("gal.length >= 6", "gal.length >= 12"), ("cur.length >= 6", "cur.length >= 12"),
               ("slice(0, 6 - gal.length)", "slice(0, 12 - gal.length)"), ('gal.length + " з 6"', 'gal.length + " з 12"')):
    script = script.replace(a_, b_)
# логотип: завантажений файл замість знака з дизайну
k = markup.index('<sc-if value="{{pcLogo}}"')
markup = markup[:k] + ('<sc-if value="{{pcLogoImgOn}}" hint-placeholder-val="{{false}}"><x-img src="{{pcLogoSrc}}" alt="Логотип" '
                       'style="width:56px;height:56px;object-fit:contain;border-radius:12px;flex:none;background:var(--bg2,#0E1512)"></x-img></sc-if>') + markup[k:]
# ── розмітка: демо-ролі, «скоро», перенести/скасувати
k = markup.index('<div class="main"')
k = markup.index(">", k) + 1
markup = markup[:k] + """
        <div class="{{topCls}}">
          <sc-for list="{{lookBtns}}" as="l"><div class="{{l.cls}}" onClick="{{l.pick}}">{{l.n}}</div></sc-for>
          <a href="{{siteHref}}" target="_blank" rel="noopener" style="margin-left:auto;color:var(--accT,#C8A24A);font-size:13px">Сторінка закладу</a>
          <div class="kout" onClick="{{logout}}">Вийти</div>
        </div>
        <div style="{{soonCss}}">{{soonTxt}}</div>
""" + markup[k:]
k = markup.index('<sc-for list="{{p.soon}}" as="b"')
e = markup.index("</sc-for>", k)
markup = markup[:e] + """
                <div style="{{b.actCss}}">
                  <div style="font-size:12px;color:var(--dim,#9AAAA1);align-self:center;margin-right:6px">{{b.srcTxt}}</div>
                  <div onClick="{{b.payGo}}" style="{{b.payCss}}">{{b.payTxt}}</div>
                  <div onClick="{{b.moveGo}}" style="{{b.moveCss}}">{{b.moveTxt}}</div>
                  <div onClick="{{b.cancelGo}}" style="{{b.cancelCss}}">{{b.cancelTxt}}</div>
                </div>
                <div style="{{b.mvCss}}">
                  <div style="font-size:12px;color:var(--dim,#9AAAA1)">День</div>
                  <div style="display:flex;gap:6px;overflow-x:auto;padding-bottom:4px"><sc-for list="{{b.mvDays}}" as="x"><div onClick="{{x.pick}}" style="{{x.css}}">{{x.n}}</div></sc-for></div>
                  <div style="font-size:12px;color:var(--dim,#9AAAA1)">Майстер</div>
                  <div style="display:flex;gap:6px;flex-wrap:wrap"><sc-for list="{{b.mvMs}}" as="x"><div onClick="{{x.pick}}" style="{{x.css}}">{{x.n}}</div></sc-for></div>
                  <div style="font-size:12px;color:var(--dim,#9AAAA1)">Година</div>
                  <div style="display:flex;gap:6px;flex-wrap:wrap"><sc-for list="{{b.mvTimes}}" as="x"><div onClick="{{x.pick}}" style="{{x.css}}">{{x.n}}</div></sc-for></div>
                  <div style="font-size:13px;color:var(--dim,#9AAAA1)">{{b.mvNote}}</div>
                  <div onClick="{{b.mvSave}}" style="{{b.mvSaveCss}}">{{b.mvSaveTxt}}</div>
                </div>
              """ + markup[e:]
# «Відкрити «Вміст»» працює й у блоках, які ще «скоро»
markup, n_ = re.subn(r'<(div|span)((?: class="[^"]*")?)((?: style="[^"]*")?) onClick="\{\{pcToInfo\}\}"', lambda m: "<%s%s%s onClick=\"{{pcToInfo}}\"" % (m.group(1), m.group(2)[:-1] + ' nlive"' if m.group(2) else ' class="nlive"', m.group(3)), markup)
assert n_ >= 1, n_
css += "\n/* на сайті: без макета браузера */\n.win>div:first-child{display:none !important}\n"


FIXEL = "".join("@font-face{font-family:'Fixel Text';font-weight:%d;font-display:swap;src:url(https://cdn.jsdelivr.net/gh/MacPaw/Fixel@514fd02ea7d70668ed3dd09fb2674ba6f70d61ee/fonts/webfonts/FixelText-%s.woff2) format('woff2')}" % (w, n)
                for w, n in ((400, "Regular"), (500, "Medium"), (600, "SemiBold"), (700, "Bold")))

# мітка на карті: справжня карта (OpenStreetMap) замість макета
m0 = markup.index('<div style="position:relative;height:190px;border-radius:calc(10px * var(--rk,1));overflow:hidden;background:var(--bg2,#0E1512)')
m1 = markup.index("{{pcAddrFull}}</div>", m0) + len("{{pcAddrFull}}</div>")
m1 = markup.index("</div>", m1) + 6
markup = markup[:m0] + '<div id="pcmap" data-own="1" style="height:200px;border-radius:calc(10px * var(--rk,1));overflow:hidden;background:var(--bg2,#0E1512);border:1px solid var(--line,#26332C)"></div>' + markup[m1:]
markup = sub1(markup, "Google ставить мітку за адресою сам. Якщо не на вході — пересуньте.", "{{pcPinHint}}")

# фото послуг: на сервер, як інші фото (а не в памʼять браузера)
s0 = script.index("var fr = new FileReader();\n            fr.onload = function () { var im = new Image();")
s1 = script.index("fr.readAsDataURL(f);", s0) + len("fr.readAsDataURL(f);")
script = script[:s0] + 'window.__A.upPhoto(f, 800, function (u) { set(name, u); }, function (m) { me.setState({ spmsg: m }); });' + script[s1:]

# «Як це бачить клієнт»: справжня сторінка закладу з неопублікованими змінами (iframe керує kab_adapter.js)
p0 = markup.index('<div style="{{pvWrap}}">')
d0 = 0
for m_ in re.finditer(r"<div\b|</div>", markup[p0:]):
    d0 += 1 if m_.group(0) == "<div" else -1
    if d0 == 0:
        p1 = p0 + m_.end(); break
markup = (markup[:p0] + '<div id="pvbox" data-own="1" style="position:relative;overflow:hidden;margin-top:10px;'
          'height:calc(100vh - 190px);min-height:440px;border-radius:calc(12px * var(--rk,1));border:1px solid var(--line,#26332C);background:var(--bg2,#0E1512)"></div>'
          + markup[p1:])
runtime = open(here + "/runtime.js", encoding="utf-8").read()
adapter = open(ADAPTER, encoding="utf-8").read()
html = """<!doctype html>
<html lang="uk">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex">
<title>Кабінет закладу</title>
<meta name="theme-color" content="#0E1512">
<script>try{var b=localStorage.getItem("zk_bg_"+location.pathname.split("/")[1]);if(/^#[0-9A-F]{6}$/i.test(b)){document.documentElement.style.background=b;document.querySelector("meta[name=theme-color]").content=b;document.write("<style>html body{background:"+b+"}</style>")}}catch(e){}</script>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css">
<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js" defer></script>
<style>
%s
%s
html,body{margin:0;min-height:100%%;background:#0E1512}
/* смуга прокрутки завжди має місце — сторінка не зсувається, коли вона зʼявляється чи зникає */
html{overflow-y:scroll;scrollbar-gutter:stable}
.nsoon{pointer-events:none;user-select:none}.nlive{pointer-events:auto}
.nsoon:not(:has(.nlive)),.nsoon:has(.nlive)>:not(:has(.nlive)):not(.nlive),.nsoon:has(.nlive)>:has(.nlive)>:not(:has(.nlive)):not(.nlive){opacity:.5}.nsoon .cardttl::after{content:" · СКОРО"}.nsoon .nsl::after{content:" · скоро"}
.kdemo{display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:12px;font-size:12px;color:var(--dim,#9AAAA1)}.kout{cursor:pointer;font-size:13px;line-height:1.3;color:var(--bad,#D98A7A);padding:6px 0 6px 10px}@media (hover:hover){.kout:hover{text-decoration:underline;text-underline-offset:3px}}
/* справжній заклад: рядка з ролями немає, посилання — у верхньому правому куті, вміст починається від верхньої лінії */
.main{position:relative}.kdemo.solo{margin-bottom:0}@media (min-width:760px){.kdemo.solo{position:absolute;right:calc(24px * var(--dk,1));top:calc(16px * var(--dk,1));z-index:3}.kdemo.solo+div{margin-right:220px}.main:has(.kdemo.solo) div:has(>div>.scrttl):is([style*="display:flex"]):not([style*="column"]){min-height:62px;align-items:flex-start !important}.main:has(.kdemo.solo) div:has(>div>.scrttl):is([style*="display:flex"]):not([style*="column"])>:not(:has(>.scrttl)){align-self:flex-end}}
.lkb{display:inline-flex;align-items:center;height:28px;padding:0 11px;box-sizing:border-box;border:1px solid var(--line3,#33433B);border-radius:calc(8px * var(--rk,1));font-size:12px;color:var(--ink,#E8E3D8);cursor:pointer}.lkb.on{background:var(--acc,#C8A24A);border-color:var(--acc,#C8A24A);color:var(--onacc,#101914);font-weight:600;cursor:default}
.galtile{cursor:pointer}[data-cmp=ph] img{cursor:pointer}
.win{overflow:clip !important}.main{overflow-x:clip !important;overflow-y:visible !important}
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
""" % (FIXEL, css, markup, runtime, script.replace("</script", "<\\/script"), adapter)
open(OUT, "w", encoding="utf-8").write(html)
print("ok", len(html))
