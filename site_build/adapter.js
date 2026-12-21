/* Справжні дані закладу на сторінці з дизайну.
   Вигляд, тексти й фото — з дизайну. Послуги, ціни, майстри, графік і вільні години — з бази бота,
   запис іде в ту саму базу (бот повідомить групу). */
(function () {
  "use strict";
  var BASE = location.pathname.replace(/\/?$/, "/");
  var NAME = BASE.split("/")[1];
  var DW0 = { 0: 1, 1: 2, 2: 3, 3: 4, 4: 5, 5: 6, 6: 7 };          // бот: 0 = Пн; сторінка: 1 = Пн
  var INFO = null, FREE = {}, LOADING = {}, COMP = null, BOOKED = null;
  function api(p, body) {
    var o = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {};
    return fetch(BASE + p, o).then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { j._code = r.status; return j; }); });
  }
  function num(t) { var d = String(t || "").replace(/\D/g, ""); return d ? +d : 0; }
  function hm(t) { var p = String(t || "0:0").split(":"); return (+p[0]) + (+p[1] || 0) / 60; }
  function iso(d) { return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2); }
  function loadDay(day) {
    if (FREE[day] || LOADING[day]) return LOADING[day];
    LOADING[day] = api("free?d=" + day).then(function (j) {
      var o = {}; (j.free || []).forEach(function (m) { o[m.id || ""] = m.times || []; });
      FREE[day] = o; delete LOADING[day];
      if (COMP) COMP.forceUpdate();
    });
    return LOADING[day];
  }

  var A = window.__A = {
    // BIZSET: графік, послуги й ціни — з бота; адреса й тексти — з дизайну
    biz: function (B) {
      var I = INFO, open = I.workdays || [];
      pageBiz(B);
      B.hours = [0, 1, 2, 3, 4, 5, 6].map(function (i) { return [open.indexOf(i) >= 0 ? 1 : 0, hm(I.from), hm(I.to)]; });
      B.rules.leadMin = 0; B.rules.gap = 0;
      B.rules.step = I.step || B.rules.step;
      var a = Math.round((new Date(I.horizon + "T00:00") - new Date(I.today + "T00:00")) / 864e5) + 1;
      if (a > 0) B.rules.ahead = a;
      var notes = {}; (B.catalog || []).forEach(function (c) { notes[c.id] = c.note; });
      B.catalog = I.services.map(function (s) { return { id: s.id, name: s.name, min: s.minutes, note: notes[s.id] || "" }; });
      var ms = {};
      I.masters.forEach(function (m) {
        var price = {};
        I.services.forEach(function (s) { if (s.by && s.by[m.id]) price[s.id] = num(s.by[m.id]); });
        ms[m.id] = { days: [0, 1, 2, 3, 4, 5, 6].map(function (i) { return (m.workdays || []).indexOf(i) >= 0 ? 1 : 0; }),
                     from: hm(m.from), to: hm(m.to), price: price };
      });
      B.masters = ms;
    },
    // майстри: список і графік — з бота; опис, стаж і кількість стрижок — з дизайну, якщо є
    masters: function (Mdesign) {
      var known = {}; Mdesign.forEach(function (x) { known[x.id] = x; });
      return INFO.masters.map(function (m) {
        var d = known[m.id] || {}, nm = d.name || m.name || "";
        var x = { id: m.id, ini: nm.charAt(0), name: nm, short: d.short || (m.name || "").split(" ")[0],
                  role: d.role || m.role || "", years: d.years || "", cuts: d.cuts || "", free: "", works: d.works || 0,
                  about: d.about || m.about || "", photo: m.photo ? BASE + m.photo : "" };
        x.days = workDays(x.id); x.daysTxt = daysText(x.days);
        return x;
      });
    },
    // вільні години — з бота, на обраний день
    after: function () {
      pageAfter();
      STEP = BIZSET.rules.step; GAP = 0;
      for (var k in BIZSET.masters) SHIFT[k] = [BIZSET.masters[k].from * 60, BIZSET.masters[k].to * 60];
      hoursFor = function (mid, dur) {
        var day = (COMP && COMP.state.sel) || TODAY_ISO();
        var f = FREE[day];
        if (!f) { loadDay(day); return []; }
        var have = f[mid] || [], set = {}; have.forEach(function (t) { set[t] = 1; });
        var toM = function (t) { return (+t.slice(0, 2)) * 60 + (+t.slice(3)); };
        return have.filter(function (t) {
          for (var k2 = 0; k2 < (dur || STEP); k2 += STEP) if (!set[hhmm(toM(t) + k2)]) return false;
          return true;
        });
      };
      nearestFree = function (limit) {
        var out = [], days = Object.keys(FREE).sort();
        for (var i = 0; i < days.length && out.length < limit; i++) {
          var all = {}; for (var m in FREE[days[i]]) FREE[days[i]][m].forEach(function (t) { all[t] = 1; });
          var w = days[i] === TODAY_ISO() ? "сьогодні" : (i === 1 && days[1] === nextIso(1) ? "завтра" : "");
          if (!w) { var dd = new Date(days[i] + "T00:00"); w = ["нд", "пн", "вт", "ср", "чт", "пт", "сб"][dd.getDay()]; }
          Object.keys(all).sort().forEach(function (t) { if (out.length < limit) out.push({ t: t, when: w, day: days[i] }); });
        }
        var last = ""; out.forEach(function (o) { o.lbl = o.when === last ? o.t : o.when + " " + o.t; last = o.when; });
        return out;
      };
      if (typeof SCREENS !== "undefined" && SCREENS.done) SCREENS.done.s = "ваш запис";
    }
  };
  // ─── вміст сторінки, опублікований у кабінеті (поки нічого не опубліковано — тексти дизайну) ───
  var PG = null;
  function MURL(fn) { return "/" + NAME + "/site/m/" + fn; }
  function mset(m) { if (!m || !m.src) return ""; var s = m.src, o = []; if (s.s) o.push(MURL(s.s) + " 400w"); if (s.m && s.m !== s.s) o.push(MURL(s.m) + " 1200w"); if (s.l && s.l !== s.m) o.push(MURL(s.l) + " 2400w"); return o.join(", "); }
  function msrc(m, k) { return m && m.src ? MURL(m.src[k] || m.src.m || m.src.l || m.src.s) : ""; }
  function pageBiz(B) {
    var P = PG, G = window.PAGE || {};
    G.bot = INFO.bot || ""; G.mapLive = true;                 // на сайті — справжня карта Google
    if (!P) return;
    if (P.name) B.name = P.name;
    if (P.phone) { B.phone = "+380" + P.phone; B.phoneTxt = "+380 " + P.phone.slice(0, 2) + " " + P.phone.slice(2, 5) + " " + P.phone.slice(5, 7) + " " + P.phone.slice(7); }
    else { B.phone = ""; B.phoneTxt = ""; }
    B.how = P.how || "";
    ["sub", "city", "street", "about", "ctaT", "ig", "tg"].forEach(function (k) { G[k] = P[k] || ""; });
    G.lead = P.lead || null;                                    // порожньо — ціни з прайсу
    G.logo = P.logo === 1 ? 1 : (P.logo && P.logo.src ? P.logo : 0);
    B.addr = [P.city, P.street].filter(Boolean).join(", ") || B.addr;
  }
  function pageAfter() {
    var P = PG; if (!P) return;
    window.FAQ = (P.faq || []).map(function (f) { return { q: f.q, a: f.a }; });
    window.GAL = (P.gal || []).map(function (m) { return msrc(m, "m"); });
    window.TPL_DEF = P.tpl || 1;
  }
  function pageVals(v) {
    var P = PG, G = window.PAGE || {};
    var ph = function (key, def) {
      var m = P ? P[key] : null;
      if (m === "none") return { on: false, src: "", set: "" };
      if (m && m.src) return { on: true, src: msrc(m, "m"), set: mset(m) };
      return { on: true, src: def, set: "" };
    };
    var h = ph("hero", "img/site/hero.webp"), d = ph("detail", "img/site/detail.webp");
    var IC = window.__IMGCSS || {}, pos = function (k, base) { var p = P && P[k + "Pos"]; return p ? base.replace(/object-position:[^;]*/, "") + ";object-position:center " + p : base; };
    v.heroSrc = h.src; v.heroSet = h.set; v.heroImgCss = h.on ? pos("hero", IC.hero || "") : (IC.hero || "") + ";visibility:hidden";
    v.detailSrc = d.src; v.detailSet = d.set; v.detailImgCss = d.on ? pos("detail", IC.detail || "") : "display:none";
    v.logoImgOn = !!(G.logo && G.logo.src); v.logoImg = v.logoImgOn ? msrc(G.logo, "s") : "";
    v.hasLogo = G.logo === 1;
    var lead = INFO.lead_min || 0;
    v.leadRule = lead ? "Запис закривається за " + (lead % 60 ? lead + " хв" : (lead / 60 === 1 ? "годину" : lead / 60 + " " + (lead / 60 < 5 ? "години" : "годин"))) + " до початку." : "";
    if (P) v.galLead = P.galSub || "";
  }
  function TODAY_ISO() { return iso(new Date()); }
  function nextIso(k) { var d = new Date(); d.setDate(d.getDate() + k); return iso(d); }

  // запис
  function wrap(comp) {
    var orig = comp.renderVals.bind(comp);
    comp.renderVals = function () {
      var v = orig(), S = comp.state;
      v.frameCss = String(v.frameCss || "").replace(/width:\d+px;height:\d+px;/, "width:100%;min-height:100vh;")
        .replace(/border-radius:[^;]*;/, "border-radius:0;").replace("overflow:hidden;", "").replace(/border:1px solid[^;]*;/, "border:0;");
      v.guest = false; v.authed = false;                 // кабінету клієнта поки немає
      v.recBox = "display:none";
      // питання — у боті (там є «Задати питання», відповідь приходить від майстрів)
      pageVals(v);                         // квитанції — лише коли є передоплата (поки в боті)
      v.recNo = BOOKED ? BOOKED.id : "";
      if (BOOKED && BOOKED.link) { v.tgLink = BOOKED.link; v.tgApp = BOOKED.link; }
      if (S.__err) v.phoneHint = S.__err;
      if (v.isForm && v.formOk) {
        var go = v.footGo;
        v.footText = S.__busy ? "Записуємо…" : "Записатися";
        v.footGo = function () {
          if (S.__busy) return;
          var mid = S.filt && S.filt !== "all" ? S.filt : (S.m || "");
          comp.setState({ __busy: true, __err: "" });
          api("book", { service: S.svc, master: mid, day: S.sel, time: S.time, name: S.fname.trim(),
                        phone: "+380" + String(S.fphone).replace(/\D/g, ""), comment: (S.fnote || "").trim(),
                        website: "" }).then(function (j) {
            if (j._code === 200 && j.ok) {
              BOOKED = j; delete FREE[S.sel];
              comp.setState({ __busy: false });
              go();
              return;
            }
            comp.setState({ __busy: false, __err: j.error || "Не вдалося записати. Спробуйте ще раз." });
            if (j._code === 409) { delete FREE[S.sel]; loadDay(S.sel); }
          }).catch(function () { comp.setState({ __busy: false, __err: "Немає звʼязку. Перевірте інтернет і спробуйте ще раз." }); });
        };
      }
      return v;
    };
  }

  function start() {
    var src = document.getElementById("logic").textContent;
    var s = document.createElement("script");
    s.textContent = src;
    document.body.appendChild(s);
    var comp = new Component({});
    COMP = comp;
    function dev() { var w = window.innerWidth; return w >= 900 ? "pc" : w >= 620 ? "tab" : "phone"; }
    comp.state.dev = dev();
    comp.state.auth = false;
    // передоплати через сайт поки немає: умови й реквізити — тільки в боті
    comp.state.pay = { pre: "off", kind: "fix", fix: 0, pct: 0, cur: "₴", ways: [] };
    window.addEventListener("resize", function () { var d = dev(); if (d !== comp.state.dev) comp.setState({ dev: d }); });
    wrap(comp);
    var tpl = document.createElement("div");
    tpl.innerHTML = document.getElementById("tpl").innerHTML;
    DCMount(document.getElementById("app"), tpl, comp);
  }

  api("info").then(function (j) {
    if (j._code !== 200) { document.getElementById("app").innerHTML = "<p style='padding:40px;font-family:sans-serif'>Сторінку не знайдено.</p>"; return; }
    INFO = j;
    return Promise.all([loadDay(TODAY_ISO()), loadDay(nextIso(1)), loadDay(nextIso(2)),
                        api("page").then(function (p) { if (p._code === 200) PG = p.page || null; })]).then(start);
  }).catch(function () {
    document.getElementById("app").innerHTML = "<p style='padding:40px;font-family:sans-serif'>Немає звʼязку із сервером. Оновіть сторінку.</p>";
  });
})();
