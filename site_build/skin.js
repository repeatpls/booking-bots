/* тема → кольори: точна копія з головної сторінки (des/Prototyp.dc.html) */
var THEMES = [
  { id: "lis", n: "Ліс", dark: 1, bg: "#0F1713", card: "#16211B", ink: "#E8E3D8", dim: "#9AAAA1", acc: "#C8A24A" },
  { id: "vuh", n: "Вугілля", dark: 1, bg: "#121212", card: "#1C1C1C", ink: "#F2F0ED", dim: "#A0A0A0", acc: "#E6B422" },
  { id: "nich", n: "Ніч", dark: 1, bg: "#0C1220", card: "#141D32", ink: "#E6ECF7", dim: "#93A1BC", acc: "#6E9BFF" },
  { id: "tern", n: "Терен", dark: 1, bg: "#150F1C", card: "#1F1729", ink: "#EDE7F5", dim: "#A697B8", acc: "#B07CF0" },
  { id: "vyno", n: "Вино", dark: 1, bg: "#17100F", card: "#221716", ink: "#F2E6E3", dim: "#B59A96", acc: "#E0685C" },
  { id: "smar", n: "Смарагд", dark: 1, bg: "#06140F", card: "#0D1F18", ink: "#E2F2EA", dim: "#8FAFA0", acc: "#35C98B" },
  { id: "papir", n: "Папір", dark: 0, bg: "#F6F3EC", card: "#FFFFFF", ink: "#1C1A17", dim: "#6B6760", acc: "#2F6F4E" },
  { id: "moloko", n: "Молоко", dark: 0, bg: "#FAFAF8", card: "#FFFFFF", ink: "#161616", dim: "#6E6E6E", acc: "#1A1A1A" },
  { id: "pisok", n: "Пісок", dark: 0, bg: "#F4EDE1", card: "#FFFDF8", ink: "#241E16", dim: "#7A6F60", acc: "#C2703A" },
  { id: "nebo", n: "Небо", dark: 0, bg: "#EEF4FA", card: "#FFFFFF", ink: "#14202C", dim: "#5F7183", acc: "#1F6FB2" },
  { id: "myata", n: "Мʼята", dark: 0, bg: "#EDF6F1", card: "#FFFFFF", ink: "#12231B", dim: "#5E7A6C", acc: "#11795A" },
  { id: "kvit", n: "Квітка", dark: 0, bg: "#FBF0F3", card: "#FFFFFF", ink: "#2A161D", dim: "#8A6B74", acc: "#C2185B" },
  { id: "tsyr", n: "Цирульня", dark: 0, bg: "#E9DFC9", card: "#F2EADA", ink: "#241C14", dim: "#5E4E3C", acc: "#1E3D31" }
];
function LUM(hex) {
  var c = [1, 3, 5].map(function (i) {
    var v = parseInt(hex.substr(i, 2), 16) / 255;
    return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
function RATIO(a, b) {
  var la = LUM(a), lb = LUM(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}
function ONACC(acc) { return RATIO("#FFFFFF", acc) >= RATIO("#14100A", acc) ? "#FFFFFF" : "#14100A"; }

function HX(h) {
  h = h.replace("#", "");
  return [parseInt(h.substr(0, 2), 16), parseInt(h.substr(2, 2), 16),
          parseInt(h.substr(4, 2), 16)];
}
function MIX(a, b, t) {
  var A = HX(a), B = HX(b), o = "#", i, v;
  for (i = 0; i < 3; i++) {
    v = Math.round(A[i] + (B[i] - A[i]) * t).toString(16);
    o += v.length < 2 ? "0" + v : v;
  }
  return o.toUpperCase();
}
// перетворює тему на набір CSS-змінних: усе всередині перемальовується разом

// підганяє колір тексту так, щоб він не зливався з жодним фоном теми
function FIT(fg, bgs, target) {
  var i, k, wr = 99, worst = bgs[0];
  for (i = 0; i < bgs.length; i++) {
    var r = RATIO(fg, bgs[i]);
    if (r < wr) { wr = r; worst = bgs[i]; }
  }
  if (wr >= target) return fg;
  var dir = LUM(worst) > 0.25 ? "#000000" : "#FFFFFF";
  for (k = 5; k <= 100; k += 5) {
    var c = MIX(fg, dir, k / 100), ok = true;
    for (i = 0; i < bgs.length; i++) if (RATIO(c, bgs[i]) < target) ok = false;
    if (ok) return c;
  }
  return dir;
}

function SKIN(thId, acc, rad, fnt, dense) {
  var T = THEMES.filter(function (x) { return x.id === thId; })[0] || THEMES[0];
  var d = !!T.dark;
  acc = acc || T.acc;
  var ok = d ? "#8FD1A6" : "#1C7A4E";
  var bad = d ? "#D98A7A" : "#B23A2B";
  // на світлих темах сторінку трохи притемнюємо, щоб картки читались як картки
  var base = d ? T.bg : MIX(T.bg, T.ink, 0.055);
  var p = {
    bg: base,
    bg2: d ? MIX(base, "#000000", 0.32) : MIX(base, T.ink, 0.05),
    bg3: d ? MIX(base, "#000000", 0.52) : MIX(base, T.ink, 0.09),
    card: T.card,
    card2: MIX(T.card, T.ink, 0.06),
    card3: MIX(T.card, T.ink, 0.03),
    line: MIX(T.card, T.ink, 0.14),
    line2: MIX(T.card, T.ink, 0.07),
    line3: MIX(T.card, T.ink, 0.27),
    ink: T.ink,
    dim: T.dim,
    dim2: MIX(T.dim, T.card, d ? 0.45 : 0.30),
    acc: acc,
    acc2: d ? MIX(acc, "#FFFFFF", 0.30) : MIX(acc, "#000000", 0.20),
    accbg: MIX(T.card, acc, d ? 0.16 : 0.12),
    accline: MIX(T.card, acc, d ? 0.42 : 0.32),
    onacc: ONACC(acc), accring: acc + "47",
    ok: ok, okbg: MIX(T.card, ok, d ? 0.18 : 0.12), okline: MIX(T.card, ok, 0.40),
    bad: bad, bad2: d ? "#B3453A" : "#C0392B",
    badbg: MIX(T.card, bad, d ? 0.18 : 0.12), badline: MIX(T.card, bad, 0.40)
  };
  var fon = [p.bg, p.bg2, p.bg3, p.card, p.card2, p.card3];
  // межі мають бути помітні на всіх поверхнях, інакше кнопка зливається з фоном
  p.line = FIT(p.line, [p.card, p.bg, p.card2], 1.5);
  p.line2 = FIT(p.line2, [p.card, p.bg], 1.3);
  p.line3 = FIT(p.line3, [p.card, p.bg], 2.2);
  p.dim = FIT(p.dim, fon, 4.0);
  p.dim2 = FIT(p.dim2, fon, 3.4);
  p.accT = FIT(acc, fon.concat([p.accbg]), 3.6);
  p.acc2T = FIT(p.acc2, fon.concat([p.accbg]), 3.4);
  p.ok = FIT(p.ok, fon.concat([p.okbg]), 3.6);
  p.bad = FIT(p.bad, fon.concat([p.badbg]), 3.6);
  var s = "", k;
  for (k in p) s += "--" + k + ":" + p[k] + ";";
  s += "--rk:" + (rad >= 100 ? 2.4 : Math.round(rad / 12 * 100) / 100) + ";";
  s += "--dk:" + (dense === "tight" ? 0.72 : 1) + ";";
  s += "--fnt:" + fnt + ";font-family:var(--fnt);color:var(--ink);";
  s += "color-scheme:" + (d ? "dark" : "light") + ";";
  return s;
}

