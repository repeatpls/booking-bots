# Збирає vkhid.html — вхід у кабінет. Стилі — з макета (tools/vkhid16.py), кольори теми — skin.js
# (та сама функція, що й на головній сторінці). Розмітка й логіка — vkhid_src.html поруч.
import re, sys
here = __file__.rsplit("/", 1)[0]
src = open(sys.argv[1], encoding="utf-8").read()              # Vkhid.dc.html
css = src[src.index("<style>") + 7:src.index("</style>")]
css = re.sub(r"@font-face\{[^}]*\}\s*|@import[^;]*;(?=\n)", "", css)
a, b = css.index(".mail{"), css.index(".biz{background") if ".biz{background" in css[css.index(".mail{"):] else css.index(".card{background")
css = css[:a] + css[css.index(".card{background"):]
css = css.replace(".win{container-type:inline-size}", "").replace("@container (min-width:620px)", "@media (min-width:620px)")
css = re.sub(r"\.mail\{padding[^}]*\}|\.mbody\{padding[^}]*\}", "", css)
bk = open(here + "/build_kab.py", encoding="utf-8").read()
ns = {}
exec(re.search(r"FIXEL = .*?\n.*?\n", bk).group(0), ns)
out = open(here + "/vkhid_src.html", encoding="utf-8").read()
out = out.replace("/*CSS*/", ns["FIXEL"] + "\n" + css).replace("/*SKIN*/", open(here + "/skin.js", encoding="utf-8").read())
open(sys.argv[2], "w", encoding="utf-8").write(out)
print("ok", len(out))
