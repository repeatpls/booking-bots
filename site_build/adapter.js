/* Справжні дані закладу на сторінці з дизайну.
   Вигляд, тексти й фото — з дизайну. Послуги, ціни, майстри, графік і вільні години — з бази бота,
   запис іде в ту саму базу (бот повідомить групу). */
(function () {
  "use strict";
  var BASE = location.pathname.replace(/\/?$/, "/");
  var NAME = BASE.split("/")[1];
  var DW0 = { 0: 1, 1: 2, 2: 3, 3: 4, 4: 5, 5: 6, 6: 7 };          // бот: 0 = Пн; сторінка: 1 = Пн
  var INFO = null, FREE = {}, BYDUR = {}, LOADING = {}, COMP = null, BOOKED = null, LASTSCR = null;
  // ?preview=1 — сторінка всередині кабінету («Як це бачить клієнт»): показує неопубліковану чернетку
  var PREVIEW = /[?&]preview=1/.test(location.search);
  if (PREVIEW) {
    var PVY = "zs_pv_y_" + location.pathname;
    window.addEventListener("scroll", function () { try { sessionStorage.setItem(PVY, String(window.scrollY)); } catch (e) {} });
    window.addEventListener("load", function () { var y = 0; try { y = +sessionStorage.getItem(PVY) || 0; } catch (e) {} setTimeout(function () { window.scrollTo(0, y); }, 250); });
  }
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
      var o = {}; (j.free || []).forEach(function (m) { o[m.id || ""] = m.times || []; BYDUR[day + "|" + (m.id || "")] = m.by || {}; });
      FREE[day] = o; delete LOADING[day];
      if (COMP) COMP.forceUpdate();
    });
    return LOADING[day];
  }

  var A = window.__A = {
    // BIZSET: графік, послуги й ціни — з бота; адреса й тексти — з дизайну
    biz: function (B) {
      var I = INFO;
      pageBiz(B);
      B.hours = I.hours.map(function (d) { return [d[0], hm(d[1]), hm(d[2])]; });
      B.rules.leadMin = 0; B.rules.gap = 0; B.rules.cancelH = I.cancel_h; B.loyal = { on: !!I.loy.on, tiers: I.loy.tiers };
      B.rules.step = I.step || B.rules.step;
      var a = Math.round((new Date(I.horizon + "T00:00") - new Date(I.today + "T00:00")) / 864e5);
      if (a > 0) B.rules.ahead = a;
      var notes = {}; (B.catalog || []).forEach(function (c) { notes[c.id] = c.note; });
      B.catalog = I.services.map(function (s) { return { id: s.id, name: s.name, min: s.minutes, mm: s.mins || {}, note: notes[s.id] || "" }; });
      var ms = {};
      I.masters.forEach(function (m) {
        var price = {};
        I.services.forEach(function (s) { if (s.by && s.by[m.id]) price[s.id] = num(s.by[m.id]); });
        ms[m.id] = { days: [0, 1, 2, 3, 4, 5, 6].map(function (i) { return (m.workdays || []).indexOf(i) >= 0 ? 1 : 0; }),
                     from: hm(m.from), to: hm(m.to), price: price };
      });
      // майстри з дизайну, яких тут немає, потрібні лише до masters() — там їх прибираємо
      for (var k0 in (B.masters || {})) if (!ms[k0]) ms[k0] = B.masters[k0];
      B.masters = ms;
    },
    // майстри: список і графік — з бота; опис, стаж і кількість стрижок — з дизайну, якщо є
    masters: function (Mdesign) {
      var known = {}; Mdesign.forEach(function (x) { known[x.id] = x; });
      var live = {}; INFO.masters.forEach(function (m) { live[m.id] = 1; });
      for (var k1 in BIZSET.masters) if (!live[k1]) delete BIZSET.masters[k1];
      if (!INFO.masters.length) {                 // усіх майстрів сховано — сторінка працює без блоку «Майстри»
        BIZSET.masters._ = { days: [0, 0, 0, 0, 0, 0, 0], from: 10, to: 10, price: {} };
        window.MLIVE = [];
        return [{ id: "_", ini: "", name: "—", short: "", role: "", years: "", cuts: "", free: "", works: 0, wl: [], hidden: true, about: "", photo: "", days: [], daysTxt: "" }];
      }
      return (window.MLIVE = INFO.masters.map(function (m) {
        var d = known[m.id] || {}, nm = m.disp || d.name || m.name || "";
        var wl = (m.works || []).map(function (w) {
          var o = { k: w.k, id: w.id };
          if (w.k === "photo" && w.src) { o.t = MURL(w.src.s || w.src.m); o.f = MURL(w.src.l || w.src.m || w.src.s); }
          if (w.k === "video") { o.t = w.p ? MURL(w.p) : ""; o.v = MURL(w.v); o.p = o.t; }
          if (w.k === "ba" && w.a && w.b) { o.t = MURL(w.a.src.s || w.a.src.m); o.t2 = MURL(w.b.src.s || w.b.src.m);
                                            o.fa = MURL(w.a.src.l || w.a.src.m); o.fb = MURL(w.b.src.l || w.b.src.m); }
          if (w.w && w.h) o.a = Math.max(0.4, Math.min(2.5, (w.k === "ba" ? 2 : 1) * w.w / w.h));
          return o;
        });
        var x = { id: m.id, ini: nm.charAt(0), name: nm, short: d.short || (m.name || "").split(" ")[0],
                  role: m.role || d.role || "", years: m.years || "", cuts: m.cuts || "", free: "", works: wl.length, wl: wl,
                  hidden: !!m.hidden, about: m.about || d.about || "", photo: m.photo ? BASE + m.photo : "", rev: m.rev || null };
        x.days = workDays(x.id); x.daysTxt = daysText(x.days);
        return x;
      }));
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
        // сервер одразу дає години для кожної тривалості послуги
        return (BYDUR[day + "|" + mid] || {})[dur] || f[mid] || [];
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
  // ─── перегляд фото на весь екран (галерея «Як у нас» тощо) ───
  var LB = { el: null, list: [], i: 0 };
  LB.close = function () { if (LB.el) { LB.el.remove(); LB.el = null; document.body.style.overflow = ""; } document.removeEventListener("keydown", LB.key); };
  LB.key = function (e) { if (e.key === "Escape") LB.close(); if (e.key === "ArrowRight") LB.go(1); if (e.key === "ArrowLeft") LB.go(-1); };
  LB.go = function (d) { var n = LB.list.length; LB.i = (LB.i + d + n) % n; LB.draw(); };
  LB.draw = function () {
    var n = LB.list.length, u = LB.list[LB.i];
    var btn = "position:absolute;top:50%;transform:translateY(-50%);width:44px;height:44px;border-radius:50%;border:0;background:rgba(255,255,255,.16);color:#fff;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0";
    LB.el.innerHTML = "<div data-x='close' style='position:absolute;inset:0'></div>"
      + (u && u.v ? "<video src='" + u.v + "' poster='" + (u.p || "") + "' controls autoplay playsinline style='position:relative;max-width:94vw;max-height:84vh;display:block;border-radius:10px;background:#000'></video>"
         : u && u.a ? "<div style='position:relative;display:flex;gap:6px;max-width:94vw'>"
             + "<div style='position:relative;flex:1;min-width:0'><img src='" + u.a + "' alt='До' style='width:100%;max-height:84vh;object-fit:contain;display:block;border-radius:10px'><span style='position:absolute;top:10px;left:10px;padding:4px 10px;border-radius:8px;background:rgba(0,0,0,.65);color:#fff;font:600 13px system-ui'>До</span></div>"
             + "<div style='position:relative;flex:1;min-width:0'><img src='" + u.b + "' alt='Після' style='width:100%;max-height:84vh;object-fit:contain;display:block;border-radius:10px'><span style='position:absolute;top:10px;left:10px;padding:4px 10px;border-radius:8px;background:rgba(0,0,0,.65);color:#fff;font:600 13px system-ui'>Після</span></div></div>"
         : "<img src='" + u + "' alt='' style='position:relative;max-width:min(1400px,94vw);max-height:84vh;display:block;border-radius:10px;box-shadow:0 10px 40px rgba(0,0,0,.5)'>")
      + (n > 1 ? "<div style='position:absolute;bottom:18px;left:0;right:0;text-align:center;color:#fff;font:14px system-ui'>" + (LB.i + 1) + " з " + n + "</div>"
               + "<button data-x='prev' aria-label='Попереднє' style='" + btn + ";left:12px'><svg width='18' height='18' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round' style='display:block;pointer-events:none'><path d='M15 5l-7 7 7 7'></path></svg></button><button data-x='next' aria-label='Наступне' style='" + btn + ";right:12px'><svg width='18' height='18' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round' style='display:block;pointer-events:none'><path d='M9 5l7 7-7 7'></path></svg></button>" : "")
      + "<button data-x='close' aria-label='Закрити' style='position:absolute;top:12px;right:12px;width:42px;height:42px;border-radius:50%;border:0;background:rgba(255,255,255,.16);color:#fff;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0'><svg width='18' height='18' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round' style='display:block;pointer-events:none'><path d='M6 6l12 12M18 6L6 18'></path></svg></button>";
  };
  LB.open = function (list, i) {
    if (!list.length) return;
    LB.close(); LB.list = list; LB.i = i || 0;
    var el = document.createElement("div");
    el.setAttribute("style", "position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,.9);display:flex;align-items:center;justify-content:center");
    el.addEventListener("click", function (e) {
      var x = e.target.closest("[data-x]"); if (!x) return;
      var k = x.getAttribute("data-x"); if (k === "close") LB.close(); else LB.go(k === "next" ? 1 : -1);
    });
    var sx = null;                                // гортання пальцем
    el.addEventListener("touchstart", function (e) { sx = e.touches[0].clientX; }, { passive: true });
    el.addEventListener("touchend", function (e) { if (sx === null) return; var d = e.changedTouches[0].clientX - sx; sx = null; if (Math.abs(d) > 50 && LB.list.length > 1) LB.go(d < 0 ? 1 : -1); });
    document.body.appendChild(el); LB.el = el; document.body.style.overflow = "hidden"; LB.draw();
    document.addEventListener("keydown", LB.key);
  };
  window.__WV = function (mid, i) {
    var m = (window.MLIVE || []).filter(function (x) { return x.id === mid; })[0]; if (!m || !m.wl.length) return;
    LB.open(m.wl.map(function (w) { return w.k === "video" ? { v: w.v, p: w.p } : w.k === "ba" ? { a: w.fa, b: w.fb } : (w.f || w.t); }), i);
  };
  document.addEventListener("click", function (e) {
    var im = e.target && e.target.closest ? e.target.closest(".galg img") : null; if (!im) return;
    var all = Array.prototype.slice.call(im.closest(".galg").querySelectorAll("img"));
    var full = window.GALFULL || [];
    LB.open(all.map(function (x, k) { return full[k] || x.currentSrc || x.src; }), all.indexOf(im));
  });
  function pageAfter() {
    var P = PG; if (!P) return;
    window.FAQ = (P.faq || []).map(function (f) { return { q: f.q, a: f.a }; });
    window.GAL = (P.gal || []).map(function (m) { return msrc(m, "m"); });
    window.GALFULL = (P.gal || []).map(function (m) { return msrc(m, "l"); });
    window.TPL_DEF = P.tpl || 1;
  }
  // «Вигляд»: тема, акцент, кути, шрифт, обкладинка, фото послуг — тільки з опублікованого на сервері
  var DEFLOOK = { th: "tsyr", acc: "#1E3D31", rad: 2, fnt: "'Commissioner',system-ui,sans-serif", cov: "photo", photo: null };
  function lookOf(P) {
    if (!P) return DEFLOOK;
    var T = (window.THEMES || []).filter(function (x) { return x.id === P.th; })[0];
    var sp = {}, k;
    for (k in (P.svcph || {})) sp[k] = msrc(P.svcph[k], "m");
    return { th: P.th || DEFLOOK.th, acc: P.acc || (T ? T.acc : DEFLOOK.acc), rad: P.rad === null || P.rad === undefined ? DEFLOOK.rad : P.rad,
             fnt: P.fnt || DEFLOOK.fnt, cov: P.cov || "photo", photo: null, tpl: P.tpl || 1, svcph: sp };
  }
  function covSvg(L) {
    var T = (window.THEMES || []).filter(function (x) { return x.id === L.th; })[0] || { card: "#1A1A1A" };
    var fill = L.cov === "grad"
      ? "<defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='" + L.acc + "'/><stop offset='1' stop-color='" + T.card + "'/></linearGradient></defs><rect width='100%' height='100%' fill='url(%23g)'/>"
      : "<rect width='100%' height='100%' fill='" + L.acc + "'/>";
    return "data:image/svg+xml;utf8," + ("<svg xmlns='http://www.w3.org/2000/svg' preserveAspectRatio='none' viewBox='0 0 16 9'>" + fill + "</svg>").replace(/#/g, "%23").replace(/%2323/g, "%23");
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
    var L = (COMP && COMP.state.pub) || DEFLOOK;
    if (L.cov === "grad" || L.cov === "flat") { v.heroSrc = covSvg(L); v.heroSet = ""; v.heroImgCss = IC.hero || ""; }
    if (P && P.pin) {                                   // мітку пересунули в кабінеті — карта й маршрут саме туди
      var ll = P.pin.lat + "," + P.pin.lng;
      v.mapSrc = "https://maps.google.com/maps?q=" + ll + "&z=17&output=embed";
      v.bizRoute = "https://www.google.com/maps/dir/?api=1&destination=" + ll;
    }
    if (L.cov === "none") v.tplCls = (v.tplCls || "") + " nocov";
    v.detailSrc = d.src; v.detailSet = d.set; v.detailImgCss = d.on ? pos("detail", IC.detail || "") : "display:none";
    v.logoImgOn = !!(G.logo && G.logo.src); v.logoImg = v.logoImgOn ? msrc(G.logo, "s") : "";
    v.hasLogo = G.logo === 1;
    var lead = INFO.lead_min || 0;
    v.leadRule = lead ? "Запис закривається за " + (lead % 60 ? lead + " хв" : (lead / 60 === 1 ? "годину" : lead / 60 + " " + (function (h) { return h % 10 === 1 && h !== 11 ? "годину" : h % 10 > 1 && h % 10 < 5 && (h < 10 || h > 20) ? "години" : "годин"; })(lead / 60))) + " до початку." : "";
    if (P) v.galLead = P.galSub || "";
  }
  function TODAY_ISO() { return iso(new Date()); }
  function nextIso(k) { var d = new Date(); d.setDate(d.getDate() + k); return iso(d); }

  // ─── передоплата: реквізити після запису, «Я оплатив», стан — від сервера ───
  var PK = "zs_pay_" + NAME, PAY_BUSY = false, PAY_ERR = "";
  function payKeep() { try { if (BOOKED && BOOKED.pay) sessionStorage.setItem(PK, JSON.stringify(BOOKED)); else sessionStorage.removeItem(PK); } catch (e) {} }
  function payAsk(said) {
    if (!BOOKED || !BOOKED.pay || PAY_BUSY) return;
    PAY_BUSY = true; PAY_ERR = ""; if (said) COMP.forceUpdate();
    api("paid", { id: BOOKED.id, key: BOOKED.key, said: !!said }).then(function (j) {
      PAY_BUSY = false;
      if (j._code !== 200) { if (said) PAY_ERR = j.error || "Не вдалося надіслати. Спробуйте ще раз."; else if (j._code === 404) BOOKED.pay.st = "gone"; }
      else { var w = BOOKED.pay.ways; j.missed = BOOKED.pay.missed; BOOKED.pay = j; if (!j.ways.length) j.ways = w; payKeep(); }
      if (COMP) COMP.forceUpdate();
    }).catch(function () { PAY_BUSY = false; if (said) { PAY_ERR = "Немає звʼязку. Перевірте інтернет і спробуйте ще раз."; COMP.forceUpdate(); } });
  }
  setInterval(function () {                        // поки екран відкритий — чи підтвердив заклад
    var p = BOOKED && BOOKED.pay;
    if (p && (p.st === "wait" || p.st === "said") && !document.hidden) payAsk(false);
  }, 5000);
  function whenTill(t) { return t ? (t.slice(0, 10) === TODAY_ISO() ? "" : "завтра, ") + t.slice(11, 16) : ""; }
  var REC_UP = 0;
  function recPick() {
    if (REC_UP || !BOOKED) return;
    var i = document.createElement("input"); i.type = "file"; i.accept = "image/jpeg,image/png,image/webp,application/pdf"; i.style.display = "none";
    document.body.appendChild(i);                      // Safari не відкриває вікно вибору для поля поза сторінкою
    i.onchange = function () { var f = i.files && i.files[0]; i.remove(); if (f) recSend(f); };
    i.click();
  }
  function recSend(f) {
    var b = BOOKED, bad = function (m) { REC_UP = 0; PAY_ERR = m; COMP.forceUpdate(); };
    if (f.size > 10 * 1024 * 1024) return bad("Файл завеликий: до 10 МБ.");
    REC_UP = 1; PAY_ERR = ""; COMP.forceUpdate();
    var x = new XMLHttpRequest(); x.open("POST", BASE + "rec?id=" + b.id + "&key=" + encodeURIComponent(b.key));
    x.setRequestHeader("Content-Type", f.type || "application/octet-stream");
    x.upload.onprogress = function (e) { if (e.lengthComputable) { REC_UP = Math.max(1, Math.min(99, Math.round(e.loaded / e.total * 100))); COMP.forceUpdate(); } };
    x.onerror = function () { bad("Немає звʼязку. Перевірте інтернет і спробуйте ще раз."); };
    x.onload = function () {
      var j = {}; try { j = JSON.parse(x.responseText); } catch (e) {}
      if (x.status !== 200) return bad(j.error || "Не вдалося надіслати. Спробуйте ще раз.");
      REC_UP = 0; if (!(j.ways || []).length) j.ways = b.pay.ways; j.missed = b.pay.missed; b.pay = j; payKeep(); COMP.forceUpdate();
    };
    x.send(f);
  }
  function payVals(v, S) {
    var p = BOOKED && BOOKED.pay;
    v.recBox = "display:none"; v.payOnCss = "display:none";
    if (!p) { v.depBoxCss = "display:none"; return; }
    var box = function (ok, bad) { return "border:1px solid " + (ok ? "var(--okline,#2F5742)" : bad ? "var(--bad,#D98A7A)" : "var(--acc,#C8A24A)") + ";background:" + (ok ? "var(--okbg,#1C3326)" : "var(--card,#131C18)") + ";padding:18px 20px;margin-top:14px"; };
    var ttl = function (ok, bad) { return "display:flex;align-items:center;gap:8px;font-size:17px;font-weight:500;color:" + (ok ? "var(--ok,#8FD1A6)" : bad ? "var(--bad,#D98A7A)" : "var(--accT,#C8A24A)"); };
    var full = num(BOOKED.price), left = full - p.deposit, st = p.st, ok = st === "said" || st === "paid", bad = st === "gone";
    v.depBoxCss = st === "wait" ? "" : "display:none";
    v.depTtl = "Передоплата " + p.deposit.toString().replace(/\B(?=(\d{3})+(?!\d))/g, " ") + " ₴";
    v.depWhy = (p.missed ? "Просимо передоплату, бо попередні візити не відбулися. " : "") + (left > 0 ? "Решту — " + String(left).replace(/\B(?=(\d{3})+(?!\d))/g, " ") + " ₴ — платите на місці. " : "") + "Тримаємо час за вами до " + whenTill(p.till) + ".";
    (v.payWays || []).forEach(function (w) { var go = w.copy; w.main = String(w.main).replace(/\s/g, "").replace(/(.{4})(?=.)/g, "$1 "); w.copy = function () { try { navigator.clipboard.writeText(String(w.main).replace(/\s/g, "")); } catch (e) {} go(); }; });
    v.recBox = box(ok, bad); v.recTtlCss = ttl(ok, bad); v.recIco = ok ? "✓" : "!";
    v.recTtl = { wait: "Переказали гроші?", said: "Дякуємо, передали закладу", paid: "Оплату підтверджено", gone: "Запис знято" }[st];
    v.recHint = PAY_ERR || { wait: "Натисніть «Я оплатив», і час залишиться за вами. Без оплати запис зніметься сам " + (whenTill(p.till).indexOf(",") > 0 ? "" : "о ") + whenTill(p.till) + ".",
      said: "Щойно побачимо надходження, підтвердимо оплату. Ваш час за вами.",
      paid: "Чекаємо вас у призначений час.",
      gone: "Час на оплату минув або запис скасовано. Запишіться ще раз, а якщо ви вже переказали гроші — зателефонуйте нам." }[st];
    v.recBtnCss = st === "wait" ? "margin-top:14px;margin-left:auto;width:fit-content;cursor:pointer;height:46px;display:flex;align-items:center;padding:0 22px;border-radius:calc(4px * var(--rk,1));font-size:14px;font-weight:500;background:var(--acc,#C8A24A);color:var(--onacc,#101914);opacity:" + (PAY_BUSY ? ".6" : "1") : "display:none";
    v.recBtnTxt = "Я оплатив"; v.recOpenPick = function () { payAsk(true); };
    if (st === "wait" && p.ask) {                      // заклад попросив квитанцію
      v.recTtl = "Надішліть квитанцію"; v.recHintCss = v.recHintCss || "";
      v.recHint = PAY_ERR || "Заклад просить підтвердження оплати: файл із банку або скрін екрана. JPG, PNG чи PDF, до 10 МБ. Тримаємо час за вами до " + whenTill(p.till) + ".";
      v.recBtnTxt = REC_UP ? "Надсилаємо… " + REC_UP + "%" : "Обрати файл"; v.recOpenPick = recPick;
    }
    if (st === "said" && p.rec) v.recTtl = "Квитанцію отримали";
    v.recWhatCss = v.recPickCss = v.recFileCss = v.recAgainCss = "display:none";
  }
  // ─── «Нагадати в Telegram»: у посиланні одноразовий код саме цього запису; бот прибирає код, щойно клієнт натисне «Почати» ───
  var TG_BUSY = false;
  function remVals(v, S) {
    var L = BOOKED && BOOKED.link, on = !!(BOOKED && BOOKED.tg), h = INFO.rem && INFO.rem.on ? INFO.rem.h.filter(function (x) { return x[0]; }) : [];
    v.remLead = L && !on && h.length ? "Натисніть кнопку — бот нагадає про візит, і там само запис можна скасувати." : "";
    v.mailForm = v.mailOk = false;                       // листів-нагадувань немає
    if (!on && (!L || !h.length)) { v.tgOff = v.remOn = false; return; }
    var q = String(L || "").replace(/^https:\/\/t\.me\/([^?]+)\?/, "tg://resolve?domain=$1&"), pc = S.dev === "pc", w = !on && S.tgStep === "wait";
    v.remOn = on; v.tgOff = !on; v.tgIdleMob = !on && !w && !pc; v.tgIdlePc = !on && !w && pc; v.tgWaitMob = w && !pc; v.tgWaitPc = w && pc;
    v.tgLink = L; v.tgApp = q; v.tgWeb = "https://web.telegram.org/k/#?tgaddr=" + encodeURIComponent(q);
    v.tgQrCss = v.tgWaitPc ? QRCSS(L) : "";
    v.remNoteShort = "Бот нагадає за " + h.map(function (x) { return x[1] + " " + (x[1] % 10 === 1 && x[1] % 100 !== 11 ? "годину" : x[1] % 10 > 1 && x[1] % 10 < 5 && (x[1] % 100 < 10 || x[1] % 100 > 20) ? "години" : "годин"); }).join(" і за ") + " до візиту.";
    if (!h.length) v.remNoteShort = "";
    v.tgCheck = function () { tgAsk(); };
  }
  function tgAsk() {
    if (TG_BUSY || !BOOKED || !BOOKED.link || BOOKED.tg) return;
    var b = BOOKED; TG_BUSY = true;
    api("tg", { c: b.link.split("p-").pop() }).then(function (j) { TG_BUSY = false; if (j._code === 200 && j.on) { b.tg = 1; payKeep(); COMP.setState({ tgStep: "" }); } })
      .catch(function () { TG_BUSY = false; });
  }
  setInterval(function () { if (COMP && COMP.state.tgStep === "wait" && !document.hidden) tgAsk(); }, 2000);
  document.addEventListener("visibilitychange", function () { if (COMP && COMP.state.tgStep === "wait" && !document.hidden) tgAsk(); });   // повернулися з Telegram
  // запис
  function wrap(comp) {
    var orig = comp.renderVals.bind(comp);
    comp.renderVals = function () {
      var v = orig(), S = comp.state;
      // назва вкладки: «ЛЕЗО - Головна сторінка», «ЛЕЗО - Майстри», «ЛЕЗО - Запис»…
      var biz = (PG && PG.name) || INFO.business || "", tt = biz + " - " + (S.page === "home" ? "Головна сторінка" : v.barTitle || v.title || "Запис");
      if (biz && document.title !== tt) document.title = tt;
      v.frameCss = String(v.frameCss || "").replace(/width:\d+px;height:\d+px;/, "width:100%;min-height:100vh;")
        .replace(/border-radius:[^;]*;/, "border-radius:0;").replace("overflow:hidden;", "").replace(/border:1px solid[^;]*;/, "border:0;");
      v.guest = false; v.authed = false;                 // кабінету клієнта поки немає
      payVals(v, S);
      // питання — у боті (там є «Задати питання», відповідь приходить від майстрів)
      // новий екран (головна, крок запису, «готово») — відкривається з самого верху
      var scr = [v.isHome, v.barTitle, v.sub].join("|");
      if (scr !== LASTSCR) { if (LASTSCR !== null) setTimeout(function () { window.scrollTo(0, 0); }, 0); LASTSCR = scr; }
      if (SYM !== "₴") CURWALK(v, 0);                       // валюта закладу — і в тому, що додали тут
      pageVals(v);                         // квитанції — лише коли є передоплата (поки в боті)
      v.recNo = BOOKED ? BOOKED.id : "";
      v.discCss = "display:none";
      if (BOOKED && BOOKED.price) v.price = BOOKED.price;
      if (BOOKED && BOOKED.discount) { v.discCss = ""; v.discTxt = "−" + BOOKED.discount + "%, було " + BOOKED.full; v.sum = String(v.sum || "").replace(/ · [^·]*₴$/, " · " + BOOKED.price); }
      remVals(v, S);
      if (S.__err) v.phoneHint = S.__err;
      if (v.isForm && v.formOk) {
        var go = v.footGo;
        v.footText = S.__busy ? "Записуємо…" : "Записатися";
        v.footGo = function () {
          if (PREVIEW) { comp.setState({ __err: "Це попередній перегляд у кабінеті — запис тут не створюється." }); return; }
          if (S.__busy) return;
          var mid = S.filt && S.filt !== "all" ? S.filt : (S.m || "");
          comp.setState({ __busy: true, __err: "" });
          api("book", { service: S.svc, master: mid, day: S.sel, time: S.time, name: S.fname.trim(),
                        phone: "+380" + String(S.fphone).replace(/\D/g, ""), comment: (S.fnote || "").trim(),
                        website: "" }).then(function (j) {
            if (j._code === 200 && j.ok) {
              BOOKED = j; delete FREE[S.sel];
              payKeep();
              comp.setState({ __busy: false, tgStep: "", pay: payOf(j.pay) });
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

  function payOf(p) {
    var R = INFO.pay;
    if (p) return { pre: "all", kind: "fix", fix: p.deposit, pct: 0, cur: "₴", ways: p.ways };
    return { pre: R.pre, kind: R.kind, fix: R.fix, pct: R.pct, cur: "₴", ways: R.pre === "off" ? [] : [{ t: "", main: "", lines: [] }] };
  }
  function start() {
    var src = document.getElementById("logic").textContent;
    var s = document.createElement("script");
    s.textContent = src;
    document.body.appendChild(s);
    var comp = new Component({});
    COMP = comp;
    // вигляд — тільки з сервера (не з памʼяті браузера кабінету на тому ж сайті)
    if (comp._look) clearInterval(comp._look);
    comp.state.pub = lookOf(PG);
    function dev() { var w = window.innerWidth; return w >= 900 ? "pc" : w >= 620 ? "tab" : "phone"; }
    comp.state.dev = dev();
    comp.state.auth = false;
    comp.state.stop = !!INFO.stop; comp.state.tgc = INFO.bot ? (PG && PG.tg ? "both" : "bot") : (PG && PG.tg ? "link" : "none"); comp.state.cur = INFO.cur;
    // умови передоплати — від сервера; самі реквізити приходять лише разом із записом
    comp.state.pay = payOf(null);
    window.addEventListener("resize", function () { var d = dev(); if (d !== comp.state.dev) comp.setState({ dev: d }); });
    wrap(comp);
    // після оновлення сторінки — той самий екран (головна, крок запису з уже обраним)
    var VK = (PREVIEW ? "zs_pv_view_" : "zs_view_") + NAME, KEEP = ["page", "flow", "step", "hist", "svc", "m", "filt", "card", "sel", "time", "fname", "fphone", "fnote", "ym"];
    try {
      var V0 = JSON.parse(sessionStorage.getItem(VK) || "null");
      if (V0 && ["home", "flow", "card", "free"].indexOf(V0.page) >= 0) {
        if (V0.sel && V0.sel < TODAY_ISO()) { delete V0.sel; delete V0.time; }
        KEEP.forEach(function (k) { if (V0[k] !== undefined) comp.state[k] = V0[k]; });
        var B0 = JSON.parse(sessionStorage.getItem(PK) || "null");       // чекаємо на оплату — реквізити лишаються після оновлення
        if (B0 && B0.pay && V0.page === "flow") { BOOKED = B0; comp.state.pay = payOf(B0.pay); setTimeout(function () { payAsk(false); }, 0); }
        if (comp.state.sel) loadDay(comp.state.sel);
      }
    } catch (e) {}
    var ss = comp.setState.bind(comp);
    comp.setState = function (p, cb) {
      ss(p, cb);
      var o = {}; KEEP.forEach(function (k) { o[k] = comp.state[k]; });
      if (BOOKED && comp.state.page !== "flow") { BOOKED = null; payKeep(); }      // пішли з екрана «Записали вас»
      if (BOOKED && !BOOKED.pay) o = { page: "home" };              // запис уже зроблено — після оновлення головна
      try { sessionStorage.setItem(VK, JSON.stringify(o)); } catch (e) {}
    };
    var tpl = document.createElement("div");
    tpl.innerHTML = document.getElementById("tpl").innerHTML;
    DCMount(document.getElementById("app"), tpl, comp);
  }

  api("info").then(function (j) {
    if (j._code !== 200) { document.getElementById("app").innerHTML = "<p style='padding:40px;font-family:sans-serif'>Сторінку не знайдено.</p>"; return; }
    INFO = j;
    return Promise.all([loadDay(TODAY_ISO()), loadDay(nextIso(1)), loadDay(nextIso(2)),
                        (PREVIEW ? fetch("/" + NAME + "/kabinet/api/page", { credentials: "same-origin" }).then(function (r) { return r.json(); })
                          .then(function (p) { PG = p && !p.fresh ? p.draft || null : null; }).catch(function () {})
                                  : api("page").then(function (p) { if (p._code === 200) PG = p.page || null; }))]).then(start);
  }).catch(function (e) {
    if (window.console) console.error(e);
    document.getElementById("app").innerHTML = "<p style='padding:40px;font-family:sans-serif'>Немає звʼязку із сервером. Оновіть сторінку.</p>";
  });
})();
