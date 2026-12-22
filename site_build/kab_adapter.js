/* Кабінет працівників на справжніх даних бота.
   Вигляд і логіка — з дизайну кабінету ЛЕЗО. Записи, клієнти, майстри, послуги й графік — з бази бота.
   Додати / перенести / скасувати — запит на сервер; бот повідомить групу й клієнта.
   Розділи, які ще не повʼязані з ботом, позначені «скоро». */
(function () {
  "use strict";
  var BASE = location.pathname.replace(/\/?$/, "/");            // /<заклад>/kabinet/
  var NAME = BASE.split("/")[1];
  var INFO = null, ROWS = [], COMP = null, PAGE0 = null;
  var LIVE = { zap: 1, kli: 1, nov: 1, nk: 1, stor: 1, port: 1, may: 1, team: 1, inv: 1, invd: 1, nal: 1, ntf: 1, stat: 1, ui: 1 };                            // що вже працює по-справжньому
  var MON = ["січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня", "листопада", "грудня"];
  var DAYS = ["Понеділок", "Вівторок", "Середа", "Четвер", "Пʼятниця", "Субота", "Неділя"];
  function api(p, body) {
    var o = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), credentials: "same-origin" }
                 : { credentials: "same-origin" };
    return fetch(BASE + "api/" + p, o).then(function (r) {
      if (r.status === 401) { location.replace("/" + NAME + "/vkhid" + (INFO ? "?e=2" : "")); return new Promise(function () {}); }   // не ввійшли або доступ закрито
      return r.json().catch(function () { return {}; }).then(function (j) { j._code = r.status; return j; });
    });
  }
  function iso(d) { return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2); }
  function shift(s, n) { var d = new Date(s + "T12:00:00"); d.setDate(d.getDate() + n); return iso(d); }
  function num(t) { var d = String(t == null ? "" : t).replace(/\D/g, ""); return d ? +d : 0; }
  function uah(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, " ") + " ₴"; }
  function hh(t) { return +(String(t || "0").split(":")[0]) || 0; }
  function digits(p) { return String(p || "").replace(/\D/g, "").slice(-9); }
  function today() { return iso(new Date()); }
  function pretty(ph) {
    var d = String(ph || "").replace(/\D/g, "");
    if (d.length >= 9) { d = d.slice(-9); return "+380 " + d.slice(0, 2) + " " + d.slice(2, 5) + " " + d.slice(5, 7) + " " + d.slice(7); }
    return ph || "—";
  }
  function store(k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } }
  function role() {
    return INFO.me.role;                                       // роль визначає сервер, він же й перевіряє права
  }
  function masterById(id) { return (INFO.masters || []).concat(INFO.off || []).filter(function (m) { return m.id === id; })[0] || null; }
  function short(nm) { return String(nm || "").split(" ")[0]; }

  // клієнти — з бази клієнтів сервера (одна картка на номер); записи бота → формат дизайну
  var CLIENTS = [], BYID = {};
  var SRCN = { bot: "прийшов через Телеграм-бот", site: "прийшов через сторінку закладу", manual: "записали вручну" };
  function bookSrc(r) {
    if (r.source === "сайт") return "Записався сам на сайті";
    if (!r.source && (r.chat_id || 0) > 0) return "Записався сам у боті";
    return "Додав" + (r.source ? " " + r.source : "") + " у кабінеті";
  }
  // «зараз» у поясі закладу — той самий запис, що й slot у базі
  function nowStamp() {
    var p = {}; new Intl.DateTimeFormat("en-CA", { timeZone: INFO.tz || "Europe/Kiev", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
      .formatToParts(new Date()).forEach(function (x) { p[x.type] = x.value; });
    return p.year + "-" + p.month + "-" + p.day + "T" + p.hour + ":" + p.minute;
  }
  function stampAdd(slot, min) {
    var m = (+slot.slice(11, 13)) * 60 + (+slot.slice(14, 16)) + min, p = function (n) { return ("0" + n).slice(-2); };
    return slot.slice(0, 11) + p(Math.floor(m / 60)) + ":" + p(m % 60);
  }
  function build() {
    var T = today(), NOW = nowStamp(), people = {}, list = [], neg = 0;
    BYID = {};
    CLIENTS.forEach(function (c) {
      var p = { id: c.id, name: c.name || "Клієнт", sex: c.sex === "ж" ? "ж" : "ч", phone: pretty(c.phone),
        insta: c.ig ? "@" + c.ig : "—", tg: c.username ? "@" + c.username : (c.chat_id ? (c.tg_name || c.name || "Telegram") + " · без ніку" : "—"),
        visits: 0, spentN: 0, miss: 0, mst: [], firstIso: String(c.first_seen || "").slice(0, 10), lastIso: "",
        note: c.note || "", _c: c };
      people[c.phone] = p; BYID[p.id] = p;
    });
    ROWS.filter(function (r) { return r.status === "new"; }).forEach(function (r) {
      var key = digits(r.phone), p = people[key];
      if (!p) {
        p = people[key || ("n:" + r.name)] = { id: --neg, name: r.name || "Клієнт", sex: "ч", phone: pretty(r.phone), insta: "—",
          tg: r.username ? "@" + r.username : "—", visits: 0, spentN: 0, miss: 0, mst: [], firstIso: "", lastIso: "", note: "", _c: null };
        BYID[p.id] = p;
      }
      var d = String(r.slot || "").slice(0, 10), t = String(r.slot || "").slice(11, 16);
      var m = short(r.master_name || (masterById(r.master_id) || {}).name || "");
      if (m && p.mst.indexOf(m) < 0) p.mst.push(m);
      // стан рахуємо за годинником закладу: почався → триває → відбувся
      var beg = r.slot.slice(0, 16) <= NOW, fin = stampAdd(r.slot, r.minutes || 60) <= NOW;
      var past = fin && !r.miss, priceN = num(r.price);
      var st, b;
      if (past) { st = "візит відбувся"; b = 3; p.visits++; p.spentN += priceN; if (!p.lastIso || d > p.lastIso) p.lastIso = d; }
      else if (r.paid) { st = r.sure ? "клієнт буде" : "оплачено"; b = 0; }
      else if ((r.deposit || 0) > 0 && r.pay_said) { st = "каже, що оплатив"; b = 1; }
      else if ((r.deposit || 0) > 0) { st = r.rec_ask ? "чекає квитанцію" : "чекає оплату"; b = 1; }
      else { st = r.sure ? "клієнт буде" : "підтверджено"; b = 0; }
      if (r.paid) p.depN = (p.depN || 0) + (r.deposit || 0);
      if (!p.firstIso || d < p.firstIso) p.firstIso = d;
      list.push({ id: r.id, d: d, t: t, p: p.id, what: r.service || "", m: m, sum: priceN ? uah(priceN) : (r.price || "—"),
                  st: st, b: b, go: beg, end: fin, miss: !!r.miss, rate: r.rating || 0, rateT: r.rated_at ? r.rating_text || "" : "", rateH: !!r.text_hide, src: bookSrc(r), min: r.minutes || 0, dsc: r.discount ? "−" + r.discount + "%" : "", full: r.discount ? r.price_full || "" : "", com: r.comment || "", rec: null });
    });
    var P = Object.keys(people).map(function (k) {
      var p = people[k], f = p.firstIso.split("-"), l = p.lastIso.split("-");
      if (p._c && p._c.vis !== undefined) { p.visits = p._c.vis; p.spentN = p._c.spent; p.miss = p._c.missn || 0; }      // за весь час, а не лише за завантажені місяці
      p.first = p.firstIso ? (+f[2]) + " " + MON[+f[1] - 1] + " " + f[0] : "—";
      p.last = p.lastIso ? (+l[2]) + " " + MON[+l[1] - 1] : "ще не був";
      if (p.lastIso) p.ago = Math.round((new Date(T) - new Date(p.lastIso)) / 864e5);
      p.spent = uah(p.spentN); p.dep = uah(p.depN || 0);
      var src = p._c && SRCN[p._c.source] ? SRCN[p._c.source] : "";
      p.tag = [p.visits ? p.visits + " " + (p.visits === 1 ? "візит" : p.visits < 5 ? "візити" : "візитів") : "новий",
               p.mst.length ? "ходить до " + p.mst.join(", ") : "", src].filter(Boolean).join(" · ");
      return p;
    });
    return { B: list, P: P };
  }

  var A = window.__A = {
    live: true,
    role: role,
    note: function (pid, text) {
      var p = BYID[pid]; if (!p || !p._c) { COMP.setState({ msg: "Цього клієнта ще немає в базі: спершу додайте номер телефону." }); return; }
      api("note", { phone: p._c.phone, note: text, by: byName() }).then(function (j) {
        if (j._code === 200) return reload().then(function () { COMP.setState({ pnDraft: null, msg: "Нотатку збережено." }); });
        COMP.setState({ msg: j.error || "Не вдалося зберегти нотатку." });
      });
    },
    noteMeta: function (pid) {
      var c = (BYID[pid] || {})._c; if (!c || !c.note_at) return "";
      var d = String(c.note_at).slice(0, 10).split("-");
      return (c.note_by || "Хтось") + ", " + (+d[2]) + " " + MON[+d[1] - 1];
    },
    newClient: function (o) {
      api("client", { name: o.name, phone: o.phone, tg: o.tg, ig: o.ig, note: o.note, sex: o.sex, by: byName() }).then(function (j) {
        if (j._code !== 200) { COMP.setState({ __err: j.error || "Не вдалося додати клієнта." }); return; }
        return reload().then(function () {
          var p = CLIENTS.filter(function (c) { return c.phone === digits(o.phone); })[0];
          if (o.then === "zap" && p) COMP.setState({ __err: "", s: "nov", dd: null, nf: { mode: "base", pid: p.id, q: "" }, msg: "" });
          else COMP.setState({ __err: "", s: "kli", nf: {}, dd: null, person: null, msg: "Клієнт доданий у базу: " + o.name + "." });
        });
      });
    },
    soon: function (k) { return LIVE[k] ? "" : " · скоро"; },
    bizName: function (d) { return INFO.business || d; },
    // підміна демо-даних дизайну справжніми; викликається перед класом Component
    data: function () {
      var X = build(), ms = INFO.masters || [];
      window.BBASE = X.B; window.BALL = X.B; window.PBASE = X.P;
      var cnt = {}; X.B.forEach(function (b) { cnt[b.what] = (cnt[b.what] || 0) + 1; });
      window.SVCS = INFO.services.map(function (s) { return [s.name, s.minutes, num(s.price), cnt[s.name] || 0]; });
      var wd = function (arr) { return [0, 1, 2, 3, 4, 5, 6].map(function (i) { return (arr || INFO.workdays).indexOf(i) >= 0 ? 1 : 0; }); };
      window.HOURS0 = DAYS.map(function (n, i) { var d = INFO.rules.days[i]; return [n, d[1], d[2], d[0]]; });
      var W = {};
      ms.forEach(function (m) {
        var f = hh(m.from || INFO.from), t = hh(m.to || INFO.to);
        W[m.short] = { d: wd(m.workdays), h: [f, t], hrs: t - f };
      });
      // прибрані з майстрів: потрібні для старих записів і щоб можна було додати назад
      (INFO.off || []).forEach(function (m) { if (!W[m.short]) W[m.short] = { d: [0, 0, 0, 0, 0, 0, 0], h: [hh(INFO.from), hh(INFO.to)], hrs: 0 }; });
      window.WORK = W;
      window.HISTSVC = {};
      window.MST = ms.concat(INFO.off || []).map(function (m) {
        var svc = INFO.services.filter(function (s) { return m.services[s.id] !== undefined; })
          .map(function (s) { var p = num(m.services[s.id]) || num(s.price); return [s.name, (m.mins || {})[s.id] || s.minutes, uah(p)]; });
        var d = wd(m.workdays), on = DAYS.filter(function (_, i) { return d[i]; }).map(function (n) { return n.slice(0, 2); });
        return { id: m.id, name: m.name, role: m.role || "Майстер", years: "", hours: on.join(", ") + " " + (m.from || INFO.from) + "–" + (m.to || INFO.to),
                 ig: "", tg: "", phone: "", spec: m.role || "", vis: true, bio: "", works: 0, svc: svc };
      });
      var I = INFO.me;
      // працівники — з сервера; майстрові він віддає лише його самого
      window.TEAM = (INFO.staff || [{ id: I.id, name: I.name, mail: I.mail, phone: I.phone, sex: I.sex, role: I.role, st: "active", seen: "зараз у системі" }])
        .map(function (p) { return { id: p.id, name: p.name, sex: p.sex, role: p.role, st: p.st, seen: p.seen, sent: p.sent, mail: p.mail, phone: p.phone }; });
      var have = window.TEAM.map(function (p) { return p.name; });
      ms.concat(role() === "master" ? [] : INFO.off || []).forEach(function (m) {     // прибрані майстри: щоб можна було повернути
        if (have.indexOf(m.name) < 0) window.TEAM.push({ id: m.id, name: m.name, sex: "ч", role: "master", st: "none", seen: "", mail: "", phone: "", _hid: 1 });
      });
      window.WHO = { name: I.name, sex: I.sex, key: I.role, m: I.role === "master" ? short(I.name) : null };
    },
    msched: function (rep) {
      var o = {};
      (INFO.masters || []).forEach(function (m) {
        var d = [0, 1, 2, 3, 4, 5, 6].map(function (i) { return (m.workdays || INFO.workdays).indexOf(i) >= 0 ? 1 : 0; });
        o[m.name] = { d: d, f: rep(hh(m.from || INFO.from)), t: rep(hh(m.to || INFO.to)) };
      });
      return o;
    },
    // запис із форми «Новий запис» і «швидкого запису» → сервер
    add: function (o) {
      var c = COMP, sv = INFO.services.filter(function (s) { return s.name === o.svc; })[0];
      var m = (INFO.masters || []).filter(function (x) { return x.short === o.m || x.name === o.m; })[0];
      if (!o.phone || digits(o.phone).length < 9) { c.setState({ __err: "Потрібен телефон клієнта: без нього бот не зможе нагадати про візит." }); return; }
      c.setState({ __busy: true, __err: "" });
      api("add", { name: o.name, phone: o.phone, service: sv ? sv.id : "", master: m ? m.id : "",
                   day: o.day, time: o.time, comment: o.com || "", price: o.price, deposit: o.dep || 0, paid: !!o.paid, by: byName() }).then(function (j) {
        if (j._code === 200) {
          return reload().then(function () {
            c.setState({ __busy: false, nf: {}, s: "zap", view: "list", day: o.day, person: null, dd: null, qz: o.qz ? { q: "" } : c.state.qz,
                         msg: "Запис створено: " + o.name + " · " + o.svc + " · " + o.day.split("-").reverse().slice(0, 2).join(".") + " о " + o.time
                              + ". Бот повідомить групу." });
          });
        }
        c.setState({ __busy: false, __err: j.error || "Не вдалося записати." });
      }).catch(function () { c.setState({ __busy: false, __err: "Немає звʼязку із сервером." }); });
    }
  };
  function byName() { return INFO.me.name; }
  // щось змінили в боті, на сайті чи на іншому пристрої — список оновлюється сам
  var REV = "", REV_BUSY = false;
  function revTick() {
    if (!COMP || !REV || REV_BUSY || document.hidden || PAY_BUSY || MV.busy) return;
    REV_BUSY = true;
    api("rev").then(function (j) { if (j._code === 200 && j.rev !== REV && !PAY_BUSY && !MV.busy) return reload(); })
      .catch(function () {}).then(function () { REV_BUSY = false; });
  }
  setInterval(revTick, 4000);
  setInterval(function () {                                       // час іде — стани міняються самі, без сервера
    if (!COMP || document.hidden || !ROWS.length) return;
    var X = build(), k = JSON.stringify(X.B.map(function (x) { return [x.go, x.end]; }));
    if (k === GOKEY) return;
    GOKEY = k; window.BBASE = X.B; window.BALL = X.B; window.PBASE = X.P; COMP.forceUpdate();
  }, 20000);
  var GOKEY = "", ACT_BUSY = false;
  function act1(what, d, msg) {
    if (ACT_BUSY) return;
    ACT_BUSY = true; d.by = byName();
    api(what, d).then(function (j) { ACT_BUSY = false; return reload().then(function () { COMP.setState({ msg: j._code === 200 ? msg : j.error || "Не вдалося зберегти. Спробуйте ще раз." }); }); })
      .catch(function () { ACT_BUSY = false; COMP.setState({ msg: "Немає звʼязку із сервером. Спробуйте ще раз." }); });
  }
  A.missAct = function (id, on) { act1("miss", { id: id, on: on }, on ? "Позначено: клієнт не прийшов. Візит не рахується, оцінку не просимо." : "Позначку знято: візит відбувся."); };
  A.textAct = function (id, hide) { act1("text", { id: id, hide: hide }, hide ? "Текст сховано із сайту. Оцінка лишилась." : "Текст знову видно на сайті."); };
  document.addEventListener("visibilitychange", revTick);
  function reload() {
    var T = today();
    return api("rows?a=" + shift(T, -180) + "&b=" + shift(T, 120)).then(function (j) {
      REV = j.rev || "";
      ROWS = j.rows || []; CLIENTS = j.clients || [];
      var X = build();
      window.BBASE = X.B; window.BALL = X.B; window.PBASE = X.P;
      if (COMP) COMP.forceUpdate();
    });
  }

  // перенести / скасувати — у картці клієнта, в «Актуальних записах»
  var MV = { id: 0, d: "", m: "", t: "", times: null, err: "", busy: false };
  function loadTimes() {
    var b = ROWS.filter(function (r) { return r.id === MV.id; })[0]; if (!b) return;
    var sv = INFO.services.filter(function (s) { return s.name === b.service; })[0];
    MV.times = null;
    api("free?d=" + MV.d + "&s=" + (sv ? sv.id : "") + "&m=" + MV.m + "&skip=" + MV.id).then(function (j) {
      var x = (j.masters || [])[0]; MV.times = x ? x.times : []; COMP.forceUpdate();
    });
  }
  function chip(on, off) {
    return "padding:7px 11px;border-radius:calc(9px * var(--rk,1));font-size:13px;cursor:pointer;white-space:nowrap;"
      + (on ? "background:var(--acc,#C8A24A);color:var(--onacc,#101914);font-weight:600"
            : off ? "border:1px solid var(--line2,#1C2621);color:var(--dim2,#5A6B61);cursor:default"
                  : "border:1px solid var(--line,#26332C);color:var(--ink,#E8E3D8)");
  }
  function rowActs(b) {
    var open = MV.id === b.id, rec = ROWS.filter(function (r) { return r.id === b.id; })[0];
    b.actCss = "display:flex;gap:8px;flex-wrap:wrap;margin:-4px 0 10px";
    var due = rec && (rec.deposit || 0) > 0 && !rec.paid && role() !== "master";
    b.payTxt = due ? "Передоплата " + uah(rec.deposit) + " надійшла" : "";
    b.payCss = due ? "padding:6px 11px;border-radius:calc(9px * var(--rk,1));font-size:13px;cursor:pointer;border:1px solid var(--acc,#C8A24A);color:var(--accT,#C8A24A)" : "display:none";
    b.payGo = function () { A.payAct(b.id, "ok"); };
    b.moveTxt = open ? "Закрити" : "Перенести";
    b.moveGo = function () {
      if (MV.id === b.id) { MV.id = 0; COMP.forceUpdate(); return; }
      MV = { id: b.id, d: b.d, m: rec ? rec.master_id : "", t: "", times: null, err: "", busy: false };
      loadTimes(); COMP.forceUpdate();
    };
    b.cancelGo = function () {
      if (!confirmCancel(b)) return;
      api("cancel", { id: b.id, by: byName() }).then(function (j) {
        if (j._code === 200) reload().then(function () { COMP.setState({ msg: "Запис скасовано. Бот повідомить групу і клієнта." }); });
        else COMP.setState({ msg: j.error || "Не вдалося скасувати." });
      });
    };
    b.mvCss = open ? "border:1px solid var(--line,#26332C);border-radius:calc(12px * var(--rk,1));padding:calc(12px * var(--dk,1));margin:0 0 12px;display:flex;flex-direction:column;gap:10px" : "display:none";
    if (!open) { b.mvDays = []; b.mvMs = []; b.mvTimes = []; return; }
    var T = today(), days = [];
    for (var i = 0; i < 21; i++) (function (d) {
      var p = d.split("-"), dow = (new Date(d + "T12:00").getDay() + 6) % 7;
      days.push({ n: ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Нд"][dow] + " " + (+p[2]) + "." + p[1], css: chip(d === MV.d),
                  pick: function () { MV.d = d; MV.t = ""; loadTimes(); COMP.forceUpdate(); } });
    })(shift(T, i));
    b.mvDays = days;
    var sv = rec ? INFO.services.filter(function (s) { return s.name === rec.service; })[0] : null;
    b.mvMs = (INFO.masters || []).filter(function (m) { return !sv || m.services[sv.id] !== undefined; }).map(function (m) {
      return { n: m.name, css: chip(m.id === MV.m), pick: function () { MV.m = m.id; MV.t = ""; loadTimes(); COMP.forceUpdate(); } };
    });
    b.mvTimes = (MV.times || []).map(function (t) {
      return { n: t, css: chip(t === MV.t), pick: function () { MV.t = t; COMP.forceUpdate(); } };
    });
    b.mvNote = MV.err || (MV.times === null ? "Шукаю вільні години…" : MV.times.length ? "" : "Цього дня вільних годин немає.");
    b.mvSaveCss = "align-self:flex-start;border-radius:calc(10px * var(--rk,1));padding:9px 16px;font-size:14px;font-weight:600;"
      + (MV.t && !MV.busy ? "cursor:pointer;background:var(--acc,#C8A24A);color:var(--onacc,#101914)" : "cursor:default;background:var(--card2,#1A231E);color:var(--dim2,#5A6B61)");
    b.mvSaveTxt = MV.busy ? "Переношу…" : MV.t ? "Перенести на " + MV.d.split("-").reverse().slice(0, 2).join(".") + " о " + MV.t : "Оберіть годину";
    b.mvSave = function () {
      if (!MV.t || MV.busy) return;
      MV.busy = true; MV.err = ""; COMP.forceUpdate();
      api("move", { id: MV.id, day: MV.d, time: MV.t, master: MV.m, by: byName() }).then(function (j) {
        MV.busy = false;
        if (j._code === 200) { MV.id = 0; reload().then(function () { COMP.setState({ msg: "Запис перенесено. Бот повідомить групу і клієнта." }); }); }
        else { MV.err = j.error || "Не вдалося перенести."; loadTimes(); COMP.forceUpdate(); }
      });
    };
  }
  var ARM = 0;
  function confirmCancel(b) {
    // другий дотик протягом 4 секунд — підтвердження (без вікон браузера)
    if (ARM === b.id) { ARM = 0; return true; }
    ARM = b.id; COMP.forceUpdate();
    setTimeout(function () { if (ARM === b.id) { ARM = 0; COMP.forceUpdate(); } }, 4000);
    return false;
  }


  // ─── «Сторінка закладу»: чернетка на сервері, одна публікація для «Вмісту» і «Вигляду» ───
  var SRV = { dirty: false, fresh: true }, MEDIA = {}, SENT = "", SAVE_T = null, SAVING = null, PG_MSG = "";
  var MURL = function (fn) { return "/" + NAME + "/site/m/" + fn; };
  var urlOf = function (m) { if (!m || !m.src) return ""; var u = MURL(m.src.s || m.src.m || m.src.l); MEDIA[u] = m; return u; };   // у кабінеті вистачає мініатюри 400 px
  var PCVIEW = {};
  var PCKEYS = ["name", "sub", "city", "street", "how", "lead", "about", "ctaT", "phone", "ig", "tg", "galSub"];
  function pcFrom(d) {
    var o = { logo: d.logo === 1 ? 1 : (d.logo && d.logo.src ? d.logo : 0), faq: (d.faq || []).map(function (f) { return { q: f.q, a: f.a }; }) };
    PCKEYS.forEach(function (k) { o[k] = d[k] || ""; });
    return o;
  }
  function phFrom(d) {
    return { hero: d.hero === "none" ? "" : d.hero && d.hero.src ? urlOf(d.hero) : (window.PHOTO0 || {}).hero || "",
             heroPos: d.heroPos || "center",
             detail: d.detail === "none" ? "" : d.detail && d.detail.src ? urlOf(d.detail) : (window.PHOTO0 || {}).detail || "",
             detailPos: d.detailPos || "center",
             gal: (d.gal || []).map(urlOf) };
  }
  function toServer() {
    var S = COMP.state, pc = S.pcDraft || S.pcPub || (PCVIEW.name !== undefined ? PCVIEW : null), ph = S.fph || window.PHOTO0 || {};
    if (!pc) return null;
    var med = function (u, def) { return !u ? "none" : MEDIA[u] ? MEDIA[u] : null; };   // null — фото з дизайну
    var o = {}; PCKEYS.forEach(function (k) { o[k] = pc[k] || ""; });
    o.faq = pc.faq || []; o.logo = pc.logo === 1 ? 1 : (pc.logo && pc.logo.src ? pc.logo : null);
    o.hero = med(ph.hero); o.heroPos = ph.heroPos || "center";
    o.detail = med(ph.detail); o.detailPos = ph.detailPos || "center";
    o.gal = (ph.gal || []).map(function (u) { return MEDIA[u]; }).filter(Boolean);
    o.tpl = +(S.tpl || (S.pub && S.pub.tpl) || window.TPL_DEF || 1);
    // «Вигляд» — те саме, що рахує дизайн кабінету для чернетки
    var PUB = S.pub || window.DEFLOOK || {}, th = S.th || PUB.th;
    var T = (window.THEMES || []).filter(function (x) { return x.id === th; })[0];
    o.th = th || null;
    o.acc = S.acc || (S.th && S.th !== PUB.th && T ? T.acc : PUB.acc) || (T ? T.acc : null);
    o.rad = S.rad === undefined || S.rad === null ? (PUB.rad === undefined ? null : PUB.rad) : S.rad;
    o.fnt = S.fnt || PUB.fnt || null;
    o.cov = S.cov || PUB.cov || "photo";
    var sp = S.svcph || PUB.svcph || {}, sv = {}, k;
    for (k in sp) if (MEDIA[sp[k]]) sv[k] = MEDIA[sp[k]];
    o.svcph = sv;
    o.pin = PIN.ll;
    return o;
  }
  function saveNow() {
    if (role() === "master") return Promise.resolve();
    var d = toServer(); if (!d) return Promise.resolve();
    var j = JSON.stringify(d); if (j === SENT) return SAVING || Promise.resolve();
    SENT = j;
    SAVING = api("page", { draft: d }).then(function (r) {
      if (r._code === 200) { SRV.dirty = r.dirty; SRV.fresh = false; PV.reload(); }
      else PG_MSG = r.error || "Не вдалося зберегти чернетку.";
      SAVING = null; if (COMP) COMP.forceUpdate();
    }).catch(function () { SAVING = null; PG_MSG = "Немає звʼязку із сервером — зміни не збережені."; COMP.forceUpdate(); });
    return SAVING;
  }
  function saveSoon() { clearTimeout(SAVE_T); SAVE_T = setTimeout(function () { SAVE_T = null; saveNow(); }, 600); }
  function applyPage(st, comp) {
    SRV.dirty = st.dirty; SRV.fresh = st.fresh;
    if (st.fresh) return;                                     // нічого не збережено — показуємо тексти дизайну
    var pub = st.pub || st.draft;
    comp.state.pcPub = pcFrom(pub);
    comp.state.pcDraft = st.dirty ? pcFrom(st.draft) : null;
    comp.state.fph = phFrom(st.draft);
    comp.state.tpl = st.draft.tpl || 1;
    // вигляд: pub — що бачать клієнти, S.th/S.acc/… — чернетка (як у дизайні)
    var lk = function (d) {
      var D = window.DEFLOOK || {}, sp = {}, k;
      for (k in (d.svcph || {})) sp[k] = urlOf(d.svcph[k]);
      return { th: d.th || D.th, acc: d.acc || D.acc, rad: d.rad === null || d.rad === undefined ? 2 : d.rad,
               fnt: d.fnt || D.fnt || "'Commissioner',system-ui,sans-serif", cov: d.cov || "photo", photo: null, tpl: d.tpl || 1, svcph: sp };
    };
    var LP = lk(pub), LD = lk(st.draft);
    comp.state.pub = LP;
    ["th", "acc", "rad", "fnt", "cov"].forEach(function (k) { comp.state[k] = LD[k] !== LP[k] ? LD[k] : undefined; });
    comp.state.accTxt = null;
    comp.state.svcph = JSON.stringify(LD.svcph) !== JSON.stringify(LP.svcph) ? LD.svcph : undefined;
    PIN.ll = st.draft.pin || null; PIN.pubLL = pub.pin || null;
    if (PIN.map) PIN.place(true);
    SENT = JSON.stringify(st.draft);
  }
  function upload(file, kind) {
    return fetch(BASE + "api/media?kind=" + kind, { method: "POST", body: file, credentials: "same-origin",
      headers: { "Content-Type": file.type || "application/octet-stream" } })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { j._code = r.status; return j; }); });
  }
  // ─── «Моє портфоліо»: зберігається одразу (без «Опублікувати») ───
  var PORT_T = null, PORT_OK = {}, PORT_BUSY = false;
  var portEnrich = function (p) {
    var prof = (p && p.prof) || {}, k;
    for (k in prof) {
      var o = prof[k];
      if (o.ava && o.ava.src) o.ava.url = MURL(o.ava.src.s || o.ava.src.m || o.ava.src.l);
      (o.works || []).forEach(function (w) {
        if (w.k === "photo" && w.src) w.t = MURL(w.src.s || w.src.m);
        if (w.k === "video") w.t = w.p ? MURL(w.p) : "";
        if (w.k === "ba" && w.a && w.b) { w.t = MURL(w.a.src.s || w.a.src.m); w.t2 = MURL(w.b.src.s || w.b.src.m); }
      });
    }
    return p;
  };
  var portBody = function () {
    var S = COMP.state;
    return { prof: S.prof || {}, mh: S.mh || {}, vis: S.vis || {}, sexes: S.sexes || {} };
  };
  // надсилаємо лише те, що змінилось: імʼя → поле. Чуже й незмінене сервер не чіпає
  var flat = function (b) {
    var o = {}, n, k;
    for (n in b.prof) for (k in b.prof[n]) o["prof\n" + n + "\n" + k] = JSON.stringify(b.prof[n][k] === undefined ? null : b.prof[n][k]);
    ["mh", "vis", "sexes"].forEach(function (p) { for (n in b[p]) o[p + "\n" + n] = JSON.stringify(b[p][n]); });
    return o;
  };
  var portDiff = function () {
    var now = flat(portBody()), d = {}, sent = {}, any = false;
    Object.keys(now).forEach(function (key) {
      if (now[key] === undefined || now[key] === PORT_OK[key]) return;
      var q = key.split("\n"), v = JSON.parse(now[key]);
      any = true; sent[key] = now[key]; d[q[0]] = d[q[0]] || {};
      if (q.length === 3) { d[q[0]][q[1]] = d[q[0]][q[1]] || {}; d[q[0]][q[1]][q[2]] = v; } else d[q[0]][q[1]] = v;
    });
    return any ? { d: d, sent: sent } : null;
  };
  var portSave = function () {
    clearTimeout(PORT_T);
    PORT_T = setTimeout(function () {
      if (PORT_BUSY) return portSave();
      var x = portDiff(); if (!x) return;
      PORT_BUSY = true;
      api("port", { port: x.d }).then(function (r) {
        PORT_BUSY = false;
        if (r._code !== 200) return COMP.setState({ wmsg: r.error || "Не вдалося зберегти портфоліо. Перевірте звʼязок." });
        for (var k in x.sent) PORT_OK[k] = x.sent[k];          // збережене — лише після відповіді сервера
        if (portDiff()) portSave();
      }).catch(function () { PORT_BUSY = false; COMP.setState({ wmsg: "Немає звʼязку із сервером — зміни не збережено. Спробую ще раз." }); setTimeout(portSave, 5000); });
    }, 300);
  };
  window.addEventListener("pagehide", function () {
    var x = COMP && portDiff(); if (!x) return;
    try { fetch(BASE + "api/port", { method: "POST", keepalive: true, credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ port: x.d }) }); } catch (e) {}
  });
  // ─── «Майстри і послуги»: каталог, ціни, тривалість, склад майстрів ───
  // У стані кабінету майстри — за імʼям, на сервері — за id. Надсилаємо лише змінене.
  var TEAM_T = null, TEAM_OK = {}, TEAM_BUSY = false, TEAM_BAD = "";
  var midOf = function (nm) {
    if (nm === "Власник") return "boss";
    var m = (INFO.masters || []).concat(INFO.off || [], INFO.staff || []).filter(function (x) { return x.name === nm; })[0];
    return m ? m.id : "";
  };
  // «зазвичай»: найменша ціна серед майстрів, якщо в каталозі ціни немає
  function usual(sid) {
    var a = (INFO.masters || []).map(function (m) { return num(m.services[sid]); }).filter(Boolean);
    return a.length ? Math.min.apply(null, a) : 0;
  }
  function teamLoad(S) {
    S.cat = INFO.services.map(function (s) { return { id: s.id, name: s.name, min: s.minutes, p: uah(num(s.price) || usual(s.id)) }; });
    S.svc = {}; S.mast = {};
    INFO.masters.concat(INFO.off || []).forEach(function (m) {
      S.svc[m.name] = INFO.services.filter(function (s) { return m.services[s.id] !== undefined; }).map(function (s) {
        return [s.id, (m.mins || {})[s.id] || s.minutes, m.services[s.id] || s.price || ""];
      });
      S.mast[m.name] = true;
    });
    (INFO.off || []).forEach(function (m) { S.mast[m.name] = false; });
    TEAM_OK = teamFlat(S);
  }
  function teamFlat(S) {
    var o = {}, k;
    (S.cat || []).forEach(function (c) { o["cat\n" + c.id] = JSON.stringify({ name: String(c.name || "").trim(), min: +c.min || 0, price: num(c.p) }); });
    for (k in (S.svc || {})) (function (mid) {
      if (mid) S.svc[k].forEach(function (r) { o["svc\n" + mid + "\n" + r[0]] = JSON.stringify({ min: +r[1] || 0, price: String(r[2] || "").replace(/\D/g, "") }); });
    })(midOf(k));
    for (k in (S.mast || {})) if (midOf(k)) o["off\n" + midOf(k)] = JSON.stringify(S.mast[k] === false);
    return o;
  }
  function teamDiff() {
    var now = teamFlat(COMP.state), d = {}, sent = {}, any = false, r = role(); TEAM_BAD = "";
    var put = function (key, v) {
      var q = key.split("\n"); any = true; d[q[0]] = d[q[0]] || {};
      if (q.length === 3) { d[q[0]][q[1]] = d[q[0]][q[1]] || {}; d[q[0]][q[1]][q[2]] = v; } else d[q[0]][q[1]] = v;
    };
    Object.keys(now).forEach(function (key) {
      if (now[key] === TEAM_OK[key]) return;
      if (key === "off\nboss" && now[key] === "true" && TEAM_OK[key] === undefined) return;
      var v = JSON.parse(now[key]), kind = key.split("\n")[0];
      if (kind === "cat" && !v.name) { TEAM_BAD = "Вкажіть назву послуги — без неї зміна не збережеться."; return; }
      if (kind !== "off" && (v.min < 5 || v.min > 600)) { TEAM_BAD = "Тривалість послуги — від 5 до 600 хвилин."; return; }
      if (kind === "svc" && v.price === "") { TEAM_BAD = "Вкажіть ціну — без неї зміна не збережеться."; return; }
      sent[key] = now[key]; put(key, v);
    });
    Object.keys(TEAM_OK).forEach(function (key) {
      if (now[key] === undefined && key.indexOf("off\n") !== 0) { sent[key] = undefined; put(key, null); }
    });
    return any ? { d: d, sent: sent, as: r } : null;
  }
  function teamSave() {
    clearTimeout(TEAM_T);
    TEAM_T = setTimeout(function () {
      if (TEAM_BUSY) return teamSave();
      var x = teamDiff();
      if (!x) { if (TEAM_BAD) say(TEAM_BAD); return; }
      TEAM_BUSY = true;
      api("team", { team: x.d, as: x.as }).then(function (r) {
        TEAM_BUSY = false;
        if (r._code !== 200) return teamFail(r, x);
        renamed(x); for (var k in x.sent) { if (x.sent[k] === undefined) delete TEAM_OK[k]; else TEAM_OK[k] = x.sent[k]; }
        INFO = r; A.data(); COMP.forceUpdate();
        if (teamDiff()) teamSave(); else if (TEAM_BAD) say(TEAM_BAD);
      }).catch(function () { TEAM_BUSY = false; say("Немає звʼязку із сервером — зміни не збережено. Спробую ще раз."); setTimeout(teamSave, 5000); });
    }, 700);
  }
  function say(m) { COMP.setState({ msg: m, wmsg: COMP.state.s === "port" ? m : "" }); }
  // фото послуг привʼязані до назви: назву змінили — фото йде за нею
  function renamed(x) {
    Object.keys(x.sent).forEach(function (k) {
      if (k.indexOf("cat\n") !== 0 || !x.sent[k] || !TEAM_OK[k]) return;
      var a = JSON.parse(TEAM_OK[k]).name, b = JSON.parse(x.sent[k]).name, S = COMP.state;
      if (a !== b) [S.svcph, S.pub && S.pub.svcph].forEach(function (o) { if (o && o[a]) { o[b] = o[a]; delete o[a]; } });
    });
    if (x.d.cat) reload();
  }
  // сервер відмовив: пояснюємо й повертаємо те, що збережено, щоб на екрані не було вигаданого
  function teamFail(r, x) {
    var S = COMP.state, back = {};
    teamLoad(back);
    S.cat = back.cat; S.svc = back.svc; S.mast = back.mast; S.mdel = null;
    var rows = (r.rows || []).slice(0, 5).map(function (b) {
      return String(b.slot).slice(8, 10) + "." + String(b.slot).slice(5, 7) + " " + String(b.slot).slice(11, 16) + " — " + b.name;
    }).join("; ");
    say((r.error || "Не вдалося зберегти.") + (rows ? " Записи: " + rows + "." : ""));
  }
  window.addEventListener("pagehide", function () {
    var x = COMP && INFO && teamDiff(); if (!x) return;
    try { fetch(BASE + "api/team", { method: "POST", keepalive: true, credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ team: x.d, as: x.as }) }); } catch (e) {}
  });
  A.portLoad = function (comp) {
    return api("port").then(function (r) {
      if (r._code !== 200) return;
      portEnrich(r);
      comp.state.prof = r.prof || {}; comp.state.mh = r.mh || {}; comp.state.vis = r.vis || {};
      comp.state.sexes = r.sexes || comp.state.sexes || {};
      PORT_OK = flat(portBody());
      comp.forceUpdate();
    });
  };
  A.portChanged = function (p) { if (p && (p.prof !== undefined || p.mh !== undefined || p.vis !== undefined || p.sexes !== undefined)) portSave(); };
  var pickFiles = function (accept, multi, cam, cb) {
    var inp = document.createElement("input");
    inp.type = "file"; inp.accept = accept; if (multi) inp.multiple = true; if (cam) inp.setAttribute("capture", cam);
    inp.style.display = "none"; document.body.appendChild(inp);
    inp.addEventListener("change", function () { var f = Array.prototype.slice.call(inp.files || []); document.body.removeChild(inp); if (f.length) cb(f); });
    inp.click();
  };
  var profEdit = function (who, fn) {
    var cur = COMP.state.prof || {}, nx = {}, q, one = {};
    for (q in cur) nx[q] = cur[q];
    if (nx[who]) for (q in nx[who]) one[q] = nx[who][q];
    fn(one); nx[who] = one;
    COMP.setState({ prof: nx });
  };
  var wmsg = function (m) { COMP.setState({ wmsg: m }); };
  var upPh = function (file) {
    if (!/^image\//.test(file.type || "")) return Promise.reject("Це не фото. Оберіть JPG, PNG або WEBP.");
    if (file.size > 15 * 1024 * 1024) return Promise.reject("Фото більше за 15 МБ. Оберіть інше.");
    return upload(file, "work").then(function (j) { if (j._code !== 200) throw (j.error || "Не вдалося завантажити фото."); return j; });
  };
  var pushWork = function (who, w) {
    profEdit(who, function (one) {
      var list = (one.works || []).slice();
      if (list.length >= 24) return;
      list.push(w); one.works = list;
    });
  };
  // ─── завантаження з відсотком: плитка зʼявляється одразу ───
  var PEND = [], PSEQ = 0;
  var uploadP = function (file, onp) {
    return new Promise(function (res) {
      var x = new XMLHttpRequest();
      x.open("POST", BASE + "api/media?kind=work");
      x.setRequestHeader("Content-Type", file.type || "application/octet-stream");
      x.upload.onprogress = function (e) { if (e.lengthComputable) onp(e.loaded / e.total); };
      x.onload = function () { var j = {}; try { j = JSON.parse(x.responseText); } catch (e) {} j._code = x.status; res(j); };
      x.onerror = function () { res({ _code: 0, error: "Немає звʼязку із сервером." }); };
      x.send(file);
    });
  };
  var vidFrame = function (file, cb) {          // кадр із відео для прев'ю, поки воно вантажиться
    try {
      var u = URL.createObjectURL(file), v = document.createElement("video");
      v.muted = true; v.playsInline = true; v.preload = "auto"; v.src = u;
      v.addEventListener("loadeddata", function () { try { v.currentTime = Math.min(0.5, (v.duration || 1) / 2); } catch (e) {} });
      v.addEventListener("seeked", function () {
        try { var c = document.createElement("canvas"); c.width = 320; c.height = Math.round(320 * v.videoHeight / Math.max(1, v.videoWidth));
              c.getContext("2d").drawImage(v, 0, 0, c.width, c.height); cb(c.toDataURL("image/jpeg", 0.7)); } catch (e) {}
        URL.revokeObjectURL(u);
      });
    } catch (e) {}
  };
  var pendNew = function (who, idx, kind, files) {
    var pd = { id: ++PSEQ, who: who, idx: idx, kind: kind, pct: 0, prev: "", prev2: "" };
    if (kind === "video") vidFrame(files[0], function (u) { pd.prev = u; COMP.forceUpdate(); });
    else { pd.prev = URL.createObjectURL(files[0]); if (files[1]) pd.prev2 = URL.createObjectURL(files[1]); }
    PEND.push(pd); COMP.forceUpdate(); return pd;
  };
  var pendSet = function (pd, f) { var n = Math.min(99, Math.floor(f * 100)); if (n !== pd.pct) { pd.pct = n; COMP.forceUpdate(); } };
  var pendEnd = function (pd) { PEND = PEND.filter(function (x) { return x !== pd; }); };
  var putWork = function (who, idx, w) {
    profEdit(who, function (one) {
      var list = (one.works || []).slice();
      if (idx === null || idx === undefined) { if (list.length < 24) list.push(w); } else list[idx] = w;
      one.works = list;
    });
  };
  var okPh = function (f) {
    if (!/^image\//.test(f.type || "")) return "Це не фото. Оберіть JPG, PNG або WEBP.";
    if (f.size > 15 * 1024 * 1024) return "Фото більше за 15 МБ. Оберіть інше.";
    return "";
  };
  var runPhoto = function (who, idx, f) {
    var e = okPh(f); if (e) return Promise.resolve(wmsg(e));
    var pd = pendNew(who, idx, "photo", [f]);
    return uploadP(f, function (x) { pendSet(pd, x); }).then(function (j) {
      pendEnd(pd);
      if (j._code !== 200) return wmsg(j.error || "Не вдалося завантажити фото.");
      pd.pct = 100; putWork(who, idx, { id: j.id, k: "photo", src: j.src, w: j.w, h: j.h, t: MURL(j.src.s || j.src.m) });
    });
  };
  var runBa = function (who, idx, fs) {
    if (fs.length !== 2) return wmsg("Оберіть рівно два фото: спершу «до», потім «після».");
    var e = okPh(fs[0]) || okPh(fs[1]); if (e) return wmsg(e);
    var pd = pendNew(who, idx, "ba", fs), a;
    var tot = fs[0].size + fs[1].size;
    uploadP(fs[0], function (x) { pendSet(pd, x * fs[0].size / tot); }).then(function (j) {
      if (j._code !== 200) throw (j.error || "Не вдалося завантажити фото.");
      a = j; return uploadP(fs[1], function (x) { pendSet(pd, (fs[0].size + x * fs[1].size) / tot); });
    }).then(function (b) {
      pendEnd(pd);
      if (b._code !== 200) return wmsg(b.error || "Не вдалося завантажити фото.");
      putWork(who, idx, { id: a.id, k: "ba", a: { src: a.src }, b: { src: b.src }, w: a.w, h: a.h,
                          t: MURL(a.src.s || a.src.m), t2: MURL(b.src.s || b.src.m) });
    }, function (e2) { pendEnd(pd); COMP.forceUpdate(); wmsg(typeof e2 === "string" ? e2 : "Не вдалося завантажити фото."); });
  };
  var runVideo = function (who, idx, f) {
    if (!/^video\//.test(f.type || "video/")) return wmsg("Це не відео. Підходять MP4 або MOV.");
    if (f.size > 50 * 1024 * 1024) return wmsg("Відео більше за 50 МБ. Скоротіть його або оберіть інше.");
    var pd = pendNew(who, idx, "video", [f]);
    // 0–60 % — передача файлу, 60–99 % — обробка на сервері, 100 % — готово
    uploadP(f, function (x) { pendSet(pd, x * 0.6); }).then(function (j) {
      if (j._code !== 200) { pendEnd(pd); COMP.forceUpdate(); return wmsg(j.error || "Не вдалося завантажити відео."); }
      var t0 = Date.now(), est = Math.max(6, (j.dur || 20) * 1.2) * 1000, tries = 0;
      var tick = setInterval(function () { pendSet(pd, 0.6 + 0.39 * Math.min(1, (Date.now() - t0) / est)); }, 400);
      var poll = function () {
        api("media?id=" + j.id).then(function (st) {
          if (st.state === "ready") {
            clearInterval(tick); pendEnd(pd);
            return putWork(who, idx, { id: j.id, k: "video", v: st.src, p: st.poster || "", t: st.poster ? MURL(st.poster) : "" });
          }
          if (st.state === "error" || st._code === 404 || ++tries > 300) {
            clearInterval(tick); pendEnd(pd); COMP.forceUpdate();
            return wmsg(st.error || "Не вдалося обробити відео. Спробуйте інший файл.");
          }
          setTimeout(poll, 1500);
        }, function () { setTimeout(poll, 3000); });
      };
      setTimeout(poll, 1200);
    });
  };
  var runKind = function (kind, who, idx) {
    wmsg("");
    if (kind === "photo") return pickFiles("image/*", idx === null, null, function (fs) {
      fs.slice(0, 24).reduce(function (pr, f) { return pr.then(function () { return runPhoto(who, idx, f); }); }, Promise.resolve());
    });
    if (kind === "ba") return pickFiles("image/*", true, null, function (fs) { runBa(who, idx, fs); });
    if (kind === "video") return pickFiles("video/mp4,video/quicktime,video/*", false, null, function (fs) { runVideo(who, idx, fs[0]); });
  };
  A.addWork = function (kind, who) { runKind(kind, who, null); };

  // ─── перегляд фото на весь екран (галерея «Як у нас» тощо) ───
  var LB = { el: null, list: [], i: 0 };
  LB.close = function () { if (LB.el) { LB.el.remove(); LB.el = null; document.body.style.overflow = ""; } document.removeEventListener("keydown", LB.key); };
  LB.key = function (e) { if (e.key === "Escape") LB.close(); if (e.key === "ArrowRight") LB.go(1); if (e.key === "ArrowLeft") LB.go(-1); };
  LB.go = function (d) { var n = LB.list.length; LB.i = (LB.i + d + n) % n; LB.draw(); };
  LB.draw = function () {
    var n = LB.list.length, u = LB.list[LB.i];
    var btn = "position:absolute;top:50%;transform:translateY(-50%);width:44px;height:44px;border-radius:50%;border:0;background:rgba(255,255,255,.16);color:#fff;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0";
    LB.el.innerHTML = "<div data-x='close' style='position:absolute;inset:0'></div>"
      + "<img src='" + u + "' alt='' style='position:relative;max-width:min(1400px,94vw);max-height:84vh;display:block;border-radius:10px;box-shadow:0 10px 40px rgba(0,0,0,.5)'>"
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
  // галерея й фото сторінки у «Вигляді»: натиск відкриває фото
  var bigOf = function (u) { var m = MEDIA[u]; return m && m.src ? MURL(m.src.l || m.src.m || m.src.s) : u; };
  document.addEventListener("click", function (e) {
    if (!e.target || !e.target.closest || e.target.closest(".gico") || e.target.closest("label")) return;
    if (Date.now() - (window.__noclick || 0) < 600) return;
    var t = e.target.closest(".galtile");
    if (t) {
      var ims = Array.prototype.slice.call(document.querySelectorAll(".galtile img"));
      var me = t.querySelector("img");
      return LB.open(ims.map(function (x) { return bigOf(x.getAttribute("src")); }), Math.max(0, ims.indexOf(me)));
    }
    var ph = e.target.closest("[data-cmp=ph] img");
    if (ph && ph.getAttribute("src")) LB.open([bigOf(ph.getAttribute("src"))], 0);
  });
  // ─── перегляд роботи на весь екран ───
  var VW = { el: null, who: "", i: 0 };
  var fullOf = function (m) { return m && m.src ? MURL(m.src.l || m.src.m || m.src.s) : ""; };
  VW.close = function () { if (VW.el) { VW.el.remove(); VW.el = null; } document.removeEventListener("keydown", VW.key); };
  VW.key = function (e) { if (e.key === "Escape") VW.close(); if (e.key === "ArrowRight") VW.go(1); if (e.key === "ArrowLeft") VW.go(-1); };
  VW.list = function () { return (((COMP.state.prof || {})[VW.who] || {}).works) || []; };
  VW.go = function (d) { var n = VW.list().length; if (!n) return VW.close(); VW.i = (VW.i + d + n) % n; VW.draw(); };
  VW.draw = function () {
    var L = VW.list(), w = L[VW.i]; if (!w) return VW.close();
    var btn = "position:absolute;top:50%;transform:translateY(-50%);width:44px;height:44px;border-radius:50%;border:0;background:rgba(255,255,255,.14);color:#fff;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0";
    var lab = "position:absolute;top:10px;left:10px;padding:4px 10px;border-radius:8px;background:rgba(0,0,0,.65);color:#fff;font:600 13px system-ui";
    var body = w.k === "video"
      ? "<video src='" + MURL(w.v) + "' poster='" + (w.p ? MURL(w.p) : "") + "' controls autoplay playsinline style='max-width:100%;max-height:78vh;display:block;border-radius:10px;background:#000'></video>"
      : w.k === "ba"
      ? "<div style='display:flex;gap:6px;max-width:100%'>"
        + "<div style='position:relative;flex:1;min-width:0'><img src='" + fullOf(w.a) + "' style='width:100%;max-height:78vh;object-fit:contain;display:block;border-radius:10px'><span style='" + lab + "'>До</span></div>"
        + "<div style='position:relative;flex:1;min-width:0'><img src='" + fullOf(w.b) + "' style='width:100%;max-height:78vh;object-fit:contain;display:block;border-radius:10px'><span style='" + lab + "'>Після</span></div></div>"
      : "<img src='" + fullOf(w) + "' style='max-width:100%;max-height:78vh;display:block;border-radius:10px'>";
    var n = L.length;
    VW.el.innerHTML =
      "<div style='position:absolute;inset:0' data-x='close'></div>"
      + "<div style='position:relative;max-width:min(1100px,92vw);margin:auto'>" + body
      + "<div style='display:flex;gap:10px;align-items:center;justify-content:center;margin-top:12px;color:#fff;font:14px system-ui'>"
      + "<span>" + (VW.i + 1) + " з " + n + (VW.i === 0 ? " · обкладинка" : "") + "</span>"
      + (VW.i ? "<button data-x='cover' style='border:1px solid rgba(255,255,255,.5);background:none;color:#fff;border-radius:9px;padding:7px 12px;font:600 13px system-ui;cursor:pointer'>Зробити обкладинкою</button>" : "")
      + "</div></div>"
      + (n > 1 ? "<button data-x='prev' style='" + btn + ";left:14px'><svg width='18' height='18' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round' style='display:block;pointer-events:none'><path d='M15 5l-7 7 7 7'></path></svg></button><button data-x='next' style='" + btn + ";right:14px'><svg width='18' height='18' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round' style='display:block;pointer-events:none'><path d='M9 5l7 7-7 7'></path></svg></button>" : "")
      + "<button data-x='close' style='position:absolute;top:14px;right:14px;width:40px;height:40px;border-radius:50%;border:0;background:rgba(255,255,255,.14);color:#fff;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0'><svg width='18' height='18' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round' style='display:block;pointer-events:none'><path d='M6 6l12 12M18 6L6 18'></path></svg></button>";
  };
  A.view = function (who, i) {
    VW.close(); VW.who = who; VW.i = i;
    var el = document.createElement("div");
    el.setAttribute("style", "position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,.88);display:flex;align-items:center;justify-content:center;padding:60px 20px 30px;box-sizing:border-box");
    el.addEventListener("click", function (e) {
      var x = e.target.closest("[data-x]"); if (!x) return;
      var k = x.getAttribute("data-x");
      if (k === "close") VW.close(); else if (k === "prev") VW.go(-1); else if (k === "next") VW.go(1);
      else if (k === "cover") {
        var i0 = VW.i; profEdit(VW.who, function (one) { var l = (one.works || []).slice(), w = l.splice(i0, 1)[0]; l.unshift(w); one.works = l; });
        VW.i = 0; VW.draw();
      }
    });
    document.body.appendChild(el); VW.el = el; VW.draw();
    document.addEventListener("keydown", VW.key);
  };
  // плитки: прев'ю з відсотком, «Замінити», перегляд
  A.worksVals = function (v, S) {
    if (!v.works || v._wWho === undefined) return;
    var who = v._wWho, list = (((S.prof || {})[who] || {}).works) || [];
    var pv = function (pd) {
      var bar = "linear-gradient(var(--acc,#C8A24A),var(--acc,#C8A24A)) left bottom/" + pd.pct + "% 4px no-repeat";
      var img = pd.prev2 ? "url(" + pd.prev + ") left center/50% 100% no-repeat,url(" + pd.prev2 + ") right center/50% 100% no-repeat"
              : pd.prev ? "url(" + pd.prev + ") center/cover no-repeat" : "var(--card2,#1A241F)";
      return { n: pd.pct + "%", view: function () {}, rep: function () {}, drop: function () {}, actCss: "display:none",
        css: (v.cssTile || "") + "background:" + bar + ",linear-gradient(rgba(0,0,0,.5),rgba(0,0,0,.5))," + img + ";"
          + "color:#fff;font-size:16px;font-weight:700;text-shadow:0 1px 3px rgba(0,0,0,.8);cursor:progress;border-style:solid;" };
    };
    v.works.forEach(function (t, i) {
      var w = list[i]; if (!w) return;
      t.view = function () { A.view(who, i); };
      t.rep = function () { runKind(w.k, who, i); };
      var pd = PEND.filter(function (x) { return x.who === who && x.idx === i; })[0];
      if (pd) { var q = pv(pd); for (var k in q) t[k] = q[k]; }
    });
    PEND.forEach(function (pd) { if (pd.who === who && (pd.idx === null || pd.idx === undefined)) v.works.push(pv(pd)); });
    if (PEND.length) v.worksEmpty = "display:none";
  };
  A.addAva = function (src, who) {
    pickFiles("image/*", false, src === "cam" ? "user" : null, function (fs) {
      wmsg("");
      upPh(fs[0]).then(function (j) {
        profEdit(who, function (one) { one.ava = { src: j.src, url: MURL(j.src.s || j.src.m) }; });
      }, function (e) { wmsg(typeof e === "string" ? e : "Не вдалося завантажити фото."); });
    });
  };
  A.upPhoto = function (file, minW, done, err) {
    if (!/^image\//.test(file.type || "")) return err("Це не фото. Оберіть JPG, PNG або WEBP.");
    if (file.size > 15 * 1024 * 1024) return err("Файл більший за 15 МБ. Оберіть інше фото.");
    err("Завантажую фото…");
    upload(file, "gal").then(function (j) {
      if (j._code !== 200) return err(j.error || "Не вдалося завантажити фото.");
      done(urlOf(j), j.w, j.h); saveSoon();
      // замале фото теж додаємо, але попереджаємо
      if (j.w < minW) err("Фото додано, але воно замале: " + j.w + " px завширшки, краще від " + minW + " px. На компʼютері воно може бути розмитим.");
    }).catch(function () { err("Немає звʼязку із сервером."); });
  };
  function pageBar(v) {
    var dirty = SRV.dirty || !!SAVE_T && !!toServer() && SENT !== JSON.stringify(toServer());
    v.pcBarCss = String(v.pcBarCss || "").replace(/background:[^;]*;border:1px solid [^;"]*/, dirty
      ? "background:var(--accbg,#2A2415);border:1px solid var(--acc,#C8A24A)" : "background:var(--card,#131C18);border:1px solid var(--line2,#1C2621)");
    v.pcBarTxt = PG_MSG || (SAVING ? "Зберігаю чернетку…" : dirty ? "Є зміни, яких клієнти ще не бачать" : "Усе опубліковано — клієнти бачать саме це");
    v.pcPubCss = "border-radius:calc(10px * var(--rk,1));padding:9px 16px;font-size:14px;font-weight:600;"
      + (dirty ? "cursor:pointer;background:var(--acc,#C8A24A);color:var(--onacc,#101914)" : "cursor:default;background:var(--card2,#1A231E);color:var(--dim2,#5A6B61)");
    v.pcUndoCss = dirty ? "cursor:pointer;font-size:13px;color:var(--dim,#9AAAA1);padding:6px 4px" : "display:none";
    var dPub = v.pcPublish, dUndo = v.pcUndo;
    v.pcPublish = function () {
      if (!dirty) return;
      clearTimeout(SAVE_T); SAVE_T = null;
      Promise.resolve(saveNow()).then(function () { return api("publish", { by: byName() }); }).then(function (r) {
        if (r._code !== 200) { PG_MSG = r.error || "Не вдалося опублікувати."; return COMP.forceUpdate(); }
        SRV.dirty = false; PG_MSG = ""; dPub(); PV.reload();
        if (r.pub && r.pub.name) document.title = r.pub.name + " - Кабінет";
        document.querySelectorAll("link[rel=icon],link[rel=apple-touch-icon]").forEach(function (l) { l.href = l.href.replace(/v=[^&]*/, "v=" + Date.now()); });
        COMP.setState({ pcPub: COMP.state.pcDraft || COMP.state.pcPub, pcDraft: null, pcMsg: "Опубліковано. Сторінка вже показує нове." });
      });
    };
    v.pcUndo = function () {
      clearTimeout(SAVE_T); SAVE_T = null;
      api("undo", {}).then(function (r) {
        if (r._code !== 200) return;
        dUndo(); applyPage(r, COMP); PV.reload(); SENT = JSON.stringify(r.draft);
        COMP.setState({ pcMsg: "Зміни скасовано." });
      });
    };
    // логотип: справжній файл
    var pc = COMP.state.pcDraft || COMP.state.pcPub || {};
    v.pcLogo = pc.logo === 1; v.pcLogoImgOn = !!(pc.logo && pc.logo.src); v.pcLogoSrc = pc.logo && pc.logo.src ? MURL(pc.logo.src.s) : "";
    v.pcNoLogo = !pc.logo;
    v.pcLogoUp = function (e) {
      var f = e && e.target && e.target.files ? e.target.files[0] : null; if (!f) return;
      PG_MSG = "Завантажую логотип…"; COMP.forceUpdate();
      upload(f, "logo").then(function (j) {
        PG_MSG = j._code === 200 ? "" : (j.error || "Не вдалося завантажити логотип.");
        if (j._code === 200) { var cur = COMP.state.pcDraft || COMP.state.pcPub, nx = {}, k; for (k in cur) nx[k] = cur[k]; nx.logo = j; COMP.setState({ pcDraft: nx }); }
        else COMP.forceUpdate();
      });
    };
  }

  // ─── мітка на карті: OpenStreetMap у кабінеті, на сайті — Google за цими координатами ───
  var PIN = { ll: null, pubLL: null, map: null, mk: null, el: null, msg: "" };
  PIN.addr = function () {
    var q = function (ph) { var e = document.querySelector('input[placeholder="' + ph + '"]'); return e ? e.value.trim() : ""; };
    var pc = COMP.state.pcDraft || COMP.state.pcPub || {};
    return [q("вулиця і будинок") || pc.street, q("Місто") || pc.city].filter(Boolean).join(", ");
  };
  PIN.mkAt = function (ll) { var keep = PIN.ll; PIN.ll = ll; PIN.place(true); PIN.ll = keep; };
  PIN.place = function (fit) {
    if (!PIN.map) return;
    if (!PIN.ll) { if (PIN.mk) { PIN.map.removeLayer(PIN.mk); PIN.mk = null; } if (PIN.shown) PIN.mkAt(PIN.shown); return; }
    var p = [PIN.ll.lat, PIN.ll.lng];
    if (!PIN.mk) {
      PIN.mk = L.marker(p, { draggable: true, icon: L.divIcon({ className: "", iconSize: [30, 30], iconAnchor: [15, 30],
        html: '<div style="width:26px;height:26px;margin:2px;border-radius:50% 50% 50% 0;transform:rotate(-45deg);background:var(--acc,#C8A24A);border:2px solid #fff;box-shadow:0 2px 6px rgba(0,0,0,.35)"></div>' }) }).addTo(PIN.map);
      PIN.mk.on("dragend", function () {
        var q = PIN.mk.getLatLng();
        PIN.ll = { lat: +q.lat.toFixed(6), lng: +q.lng.toFixed(6) }; PIN.msg = "Мітку пересунуто. Клієнти побачать після «Опублікувати».";
        saveSoon(); COMP.forceUpdate();
      });
    } else PIN.mk.setLatLng(p);
    if (fit) PIN.map.setView(p, 17);
  };
  PIN.find = function (auto) {
    auto = auto === true;                     // перший показ: мітка за адресою, без зміни чернетки
    var a = PIN.addr(); if (!a && auto) return; if (!a) { PIN.msg = "Спершу впишіть місто й адресу вище."; return COMP.forceUpdate(); }
    PIN.msg = "Шукаю адресу на карті…"; COMP.forceUpdate();
    fetch("https://nominatim.openstreetmap.org/search?format=json&limit=1&accept-language=uk&countrycodes=ua&q=" + encodeURIComponent(a))
      .then(function (r) { return r.json(); }).then(function (j) {
        if ((!j || !j[0]) && auto) return;
        if (!j || !j[0]) { PIN.msg = "Не знайшли цю адресу. Перетягніть мітку на карті вручну."; if (!PIN.ll) { var c = PIN.map.getCenter(); PIN.ll = { lat: +c.lat.toFixed(6), lng: +c.lng.toFixed(6) }; PIN.place(false); saveSoon(); } return COMP.forceUpdate(); }
        var ll = { lat: +(+j[0].lat).toFixed(6), lng: +(+j[0].lon).toFixed(6) };
        if (auto) { PIN.ll = null; PIN.shown = ll; PIN.mkAt(ll); return; }
        PIN.ll = ll; PIN.msg = "Мітку поставлено за адресою. Якщо не на вході — перетягніть її."; PIN.place(true); saveSoon(); COMP.forceUpdate();
      }).catch(function () { PIN.msg = "Карта зараз не відповідає. Спробуйте ще раз."; COMP.forceUpdate(); });
  };
  PIN.tick = function () {
    var el = document.getElementById("pcmap");
    if (!el || !window.L) return;
    if (el === PIN.el && PIN.map) { if (el.offsetWidth) PIN.map.invalidateSize(); return; }
    if (PIN.map) { try { PIN.map.remove(); } catch (e) {} PIN.map = null; PIN.mk = null; }
    PIN.el = el;
    PIN.map = L.map(el, { scrollWheelZoom: false }).setView([49.42, 26.99], 13);   // поки немає мітки — центр міста
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "© OpenStreetMap" }).addTo(PIN.map);
    PIN.map.on("click", function (e) {
      PIN.ll = { lat: +e.latlng.lat.toFixed(6), lng: +e.latlng.lng.toFixed(6) };
      PIN.msg = "Мітку пересунуто. Клієнти побачать після «Опублікувати»."; PIN.place(false); saveSoon(); COMP.forceUpdate();
    });
    if (PIN.ll) PIN.place(true); else PIN.find(true);
  };
  setInterval(function () { if (COMP) PIN.tick(); }, 400);

  // ─── «Як це бачить клієнт»: справжня сторінка (з чернеткою) у зменшеному вигляді ───
  var PV = { el: null, fr: null, key: "", W: { phone: 390, tab: 820, pc: 1280 } };
  PV.tick = function () {
    var el = document.getElementById("pvbox");
    if (!el) { PV.el = null; return; }
    if (el !== PV.el || !PV.fr || PV.fr.parentNode !== el) {
      PV.el = el; el.innerHTML = ""; PV.key = "";
      var f = document.createElement("iframe");
      f.src = "/" + NAME + "/site/?preview=1"; f.title = "Як це бачить клієнт";
      f.setAttribute("style", "position:absolute;left:0;top:0;border:0;transform-origin:0 0;background:#fff");
      el.appendChild(f); PV.fr = f;
    }
    var dev = COMP.state.pvd || "phone", w = PV.W[dev] || 390, bw = el.clientWidth, bh = el.clientHeight;
    if (!bw || !bh) return;
    var sc = Math.min(1, bw / w), key = dev + ":" + bw + "x" + bh;
    if (key === PV.key) return;
    PV.key = key;
    PV.fr.style.width = w + "px"; PV.fr.style.height = Math.ceil(bh / sc) + "px"; PV.fr.style.transform = "scale(" + sc + ")"; PV.fr.style.left = Math.max(0, Math.round((bw - w * sc) / 2)) + "px";
  };
  PV.reload = function () { try { if (PV.fr) PV.fr.contentWindow.location.reload(); } catch (e) {} };
  setInterval(function () { if (COMP) PV.tick(); }, 300);

  // ─── Вміст: розділювач під «Головним блоком» на одній лінії з розділювачем у «Шапці» ───
  var ALN = function () {
    var cols = document.querySelector(".pccols"); if (!cols) return;
    var c0 = cols.children[0], c1 = cols.children[1]; if (!c0 || !c1) return;
    var ta = c0.querySelectorAll("textarea"), s0 = c0.querySelectorAll(".pcsep"), s1 = c1.querySelectorAll(".pcsep");
    if (ta.length < 2 || s0.length < 2 || !s1.length) return;
    var grid = getComputedStyle(cols).display === "grid";
    var row = Math.abs(ta[0].getBoundingClientRect().top - ta[1].getBoundingClientRect().top) < 2;
    if (!grid || !row) { if (ta[0].style.height) { ta[0].style.height = ""; ta[1].style.height = ""; } return; }
    var d = s1[s1.length - 1].getBoundingClientRect().top - s0[1].getBoundingClientRect().top;
    if (Math.abs(d) < 1) return;
    var h = Math.max(52, Math.round(ta[0].offsetHeight + d));
    ta[0].style.height = h + "px"; ta[1].style.height = h + "px";
  };
  setInterval(function () { if (COMP) ALN(); }, 300);

  // ─── галерея: перетягування фото мишкою (на телефоні — стрілки ‹ ›) ───
  var DG = null;
  var dgClean = function () { DG = null; document.querySelectorAll(".galtile.drag,.galtile.over").forEach(function (x) { x.classList.remove("drag"); x.classList.remove("over"); }); };
  document.addEventListener("dragstart", function (e) {
    var t = e.target && e.target.closest ? e.target.closest(".galtile") : null; if (!t) return;
    DG = +t.getAttribute("data-gi"); t.classList.add("drag");
    try { e.dataTransfer.setData("text/plain", "g"); e.dataTransfer.effectAllowed = "move"; } catch (x) {}
  });
  document.addEventListener("dragover", function (e) {
    var t = e.target && e.target.closest ? e.target.closest(".galtile") : null; if (DG === null || !t) return;
    e.preventDefault();
    document.querySelectorAll(".galtile.over").forEach(function (x) { if (x !== t) x.classList.remove("over"); }); t.classList.add("over");
  });
  document.addEventListener("drop", function (e) {
    var t = e.target && e.target.closest ? e.target.closest(".galtile") : null; if (DG === null || !t) return;
    e.preventDefault();
    var from = DG, to = +t.getAttribute("data-gi"); dgClean();
    if (from === to) return;
    var S = COMP.state, ph = S.fph || window.PHOTO0 || {}, g = (ph.gal || []).slice(), x = g.splice(from, 1)[0];
    g.splice(to, 0, x);
    COMP.setState({ fph: { hero: ph.hero, heroPos: ph.heroPos, detail: ph.detail, detailPos: ph.detailPos, gal: g },
      fmsg: "Порядок змінено. Клієнти побачать після «Опублікувати»." });
  });
  document.addEventListener("dragend", dgClean);
  // на телефоні: утримати фото ~0,4 с — і тягнути пальцем
  var TD = { t: null, from: null, on: false, x: 0, y: 0, over: null };
  var tdReset = function () { clearTimeout(TD.t); TD.on = false; TD.from = null;
    document.querySelectorAll(".galtile.tdrag,.galtile.over").forEach(function (x) { x.classList.remove("tdrag"); x.classList.remove("over"); }); };
  document.addEventListener("touchstart", function (e) {
    var t = e.target && e.target.closest ? e.target.closest(".galtile") : null;
    if (!t || e.target.closest(".gico") || e.touches.length > 1) return;
    TD.from = +t.getAttribute("data-gi"); TD.x = e.touches[0].clientX; TD.y = e.touches[0].clientY; TD.over = null;
    clearTimeout(TD.t);
    TD.t = setTimeout(function () { TD.on = true; t.classList.add("tdrag"); try { navigator.vibrate && navigator.vibrate(15); } catch (x) {} }, 400);
  }, { passive: true });
  document.addEventListener("touchmove", function (e) {
    if (TD.from === null) return;
    var p = e.touches[0];
    if (!TD.on) { if (Math.abs(p.clientX - TD.x) + Math.abs(p.clientY - TD.y) > 10) { clearTimeout(TD.t); TD.from = null; } return; }
    e.preventDefault();
    var el = document.elementFromPoint(p.clientX, p.clientY), t = el && el.closest ? el.closest(".galtile") : null;
    document.querySelectorAll(".galtile.over").forEach(function (x) { if (x !== t) x.classList.remove("over"); });
    if (t) { t.classList.add("over"); TD.over = +t.getAttribute("data-gi"); }
  }, { passive: false });
  document.addEventListener("touchend", function () {
    var on = TD.on, from = TD.from, to = TD.over; tdReset();
    if (on) window.__noclick = Date.now();
    if (!on || from === null || to === null || from === to) return;
    var S = COMP.state, ph = S.fph || window.PHOTO0 || {}, g = (ph.gal || []).slice(), x = g.splice(from, 1)[0];
    g.splice(to, 0, x);
    COMP.setState({ fph: { hero: ph.hero, heroPos: ph.heroPos, detail: ph.detail, detailPos: ph.detailPos, gal: g },
      fmsg: "Порядок змінено. Клієнти побачать після «Опублікувати»." });
  });
  document.addEventListener("touchcancel", tdReset);
  document.addEventListener("contextmenu", function (e) { if (e.target && e.target.closest && e.target.closest(".galtile")) e.preventDefault(); });
  PIN.go = function () { PIN.find(false); };

  // ─── «Працівники і доступи»: кожна дія — на сервер, на екрані — його відповідь ───
  var ST_BUSY = false;
  function staffGo(d, then) {
    if (ST_BUSY) return;
    ST_BUSY = true; COMP.setState({ dMsg: d.do === "add" || d.do === "resend" ? "Надсилаю лист…" : "Зберігаю…" });
    api("staff", d).then(function (r) {
      ST_BUSY = false;
      var ok = r._code === 200, st = { dMsg: ok ? r.msg || "" : r.error || "Не вдалося зберегти. Спробуйте ще раз.", rolePick: null, del: null };
      if (ok) {
        INFO = r; A.data(); var S = COMP.state;
        teamLoad(S);
        // новий майстер спершу прихований від клієнтів — беремо це з сервера
        if (d.do === "add" || d.do === "role") A.portLoad(COMP);
        if ((r.rows || []).length) st.dMsg += " Записи: " + r.rows.slice(0, 5).map(function (b) {
          return String(b.slot).slice(8, 10) + "." + String(b.slot).slice(5, 7) + " " + String(b.slot).slice(11, 16) + " — " + b.name; }).join("; ") + ".";
        for (var k in then || {}) st[k] = then[k];
        st.linkFor = d.do === "add" ? (window.TEAM.filter(function (t) { return t.mail === String(d.mail).toLowerCase(); })[0] || {}).name : null;
      }
      COMP.setState(st);
    }).catch(function () { ST_BUSY = false; COMP.setState({ dMsg: "Немає звʼязку із сервером. Спробуйте ще раз." }); });
  }
  function idOf(nm) { return (window.TEAM.filter(function (t) { return t.name === nm; })[0] || {}).id; }
  function newKey(o) { for (var k in (o || {})) if (idOf(k)) return k; return null; }
  // дизайн змінює лише стан на екрані; тут ці зміни стають запитами
  // посилання приходить із сервера, а Safari дозволяє копіювати лише в момент дотику — тому віддаємо буферу «обіцянку»
  function linkGo(nm) {
    if (ST_BUSY) return;
    ST_BUSY = true;
    var got = api("staff", { do: "link", id: idOf(nm) }).then(function (r) {
      ST_BUSY = false;
      if (r._code !== 200) { COMP.setState({ dMsg: r.error || "Не вдалося створити посилання.", copied: null }); throw 0; }
      INFO = r; A.data(); teamLoad(COMP.state);
      return r;
    });
    var byHand = function (r) { COMP.setState({ linkFor: null, copied: null, dMsg: "Браузер не дав скопіювати. Виділіть і скопіюйте самі: " + r.link }); };
    var done = function (r) { COMP.setState({ linkFor: null, copied: "l:" + nm, dMsg: r.msg }); };
    var put;
    try {
      put = navigator.clipboard.write([new ClipboardItem({ "text/plain": got.then(function (r) { return new Blob([r.link], { type: "text/plain" }); }) })]);
    } catch (e) { put = Promise.reject(e); }
    put.catch(function () { return got.then(function (r) { return navigator.clipboard.writeText(r.link); }); })
      .then(function () { return got.then(done); }, function () { return got.then(byHand); })
      .catch(function () { if (ST_BUSY) { ST_BUSY = false; COMP.setState({ dMsg: "Немає звʼязку із сервером. Спробуйте ще раз." }); } });
  }
  function staffAct(p) {
    var k;
    if (p.linked) { if (idOf(p.linked)) linkGo(p.linked); return true; }
    if (p.added) { var a = p.added[p.added.length - 1];
      staffGo({ do: "add", name: a.name, mail: a.mail, phone: a.phone, sex: a.sex, role: a.role }, { s: "team", invName: "", invMail: "", invTg: "" }); return true; }
    if (p.mails && (k = newKey(p.mails))) { staffGo({ do: "mail", id: idOf(k), mail: p.mails[k] }, { dMail: null }); return true; }
    if (p.resent && (k = newKey(p.resent))) { staffGo({ do: "resend", id: idOf(k) }); return true; }
    if (p.roles && (k = newKey(p.roles))) { staffGo({ do: "role", id: idOf(k), role: p.roles[k] }); return true; }
    if (p.gone && (k = newKey(p.gone))) { staffGo({ do: "del", id: idOf(k) }, { s: "team", invView: null }); return true; }
    return false;
  }
  // ─── «Обережна зона» ───
  var ZMSG = "", Z_BUSY = false;
  A.dumpHref = BASE + "api/dump";
  A.zone = function () { var z = INFO.zone || {}; z.msg = ZMSG; return z; };
  A.zoneDo = function (d) {
    if (Z_BUSY) return; Z_BUSY = true; ZMSG = "Зберігаю…"; COMP.forceUpdate();
    api("zone", d).then(function (r) {
      Z_BUSY = false;
      if (r._code !== 200) { ZMSG = r.error || "Не вдалося. Спробуйте ще раз."; return COMP.forceUpdate(); }
      INFO = r; ZMSG = d.do === "stop" ? "" : r.msg; A.data(); teamLoad(COMP.state); COMP.forceUpdate();
    }).catch(function () { Z_BUSY = false; ZMSG = "Немає звʼязку із сервером. Спробуйте ще раз."; COMP.forceUpdate(); });
  };

  // ─── «Статистика»: період бере сервер; нові записи підтягуються самі ───
  var STC = {}, ST_ERR = "", ST_ASK = "";
  function statLoad(k, a, b) {
    if (ST_ASK === k) return; ST_ASK = k;
    api("stat?a=" + a + "&b=" + b).then(function (j) {
      if (ST_ASK === k) ST_ASK = "";
      if (j._code === 200) { if (Object.keys(STC).length > 8) STC = {}; STC[k] = { j: j, rev: REV, at: Date.now() }; ST_ERR = ""; }
      else ST_ERR = j.error || "Не вдалося порахувати. Оновіть сторінку.";
      COMP.forceUpdate();
    }).catch(function () { if (ST_ASK === k) ST_ASK = ""; if (!STC[k]) { ST_ERR = "Немає звʼязку із сервером. Оновіть сторінку."; COMP.forceUpdate(); } });
  }
  A.stat = function (a, b) {
    var k = a + "|" + b, c = STC[k];
    if (c ? c.rev !== REV || Date.now() - c.at > 60000 : !ST_ERR) statLoad(k, a, b);
    if (c) ST_ERR = "";
    return c ? c.j : null;
  };
  A.statErr = function () { return ST_ERR; };
  A.statHref = function (a, b) { return BASE + "api/statx?a=" + a + "&b=" + b; };
  A.statKeep = function (on) {
    api("keep", { on: on }).then(function (j) {
      if (j._code !== 200) return COMP.setState({ msg: j.error || "Не вдалося зберегти." });
      Object.keys(STC).forEach(function (k) { STC[k].j.keep = on ? 1 : 0; }); COMP.forceUpdate();
    }).catch(function () { COMP.setState({ msg: "Немає звʼязку із сервером. Спробуйте ще раз." }); });
  };
  A.priceAct = function (id, n) { STC = {}; act1("price", { id: id, price: n }, "Суму візиту змінено. Статистика рахує вже нову."); };

  // ─── «Вигляд кабінету»: зберігається за працівником; колір фону памʼятає й браузер, щоб сторінка не блимала ───
  var LK_T = null;
  A.lookSave = function (o) {
    clearTimeout(LK_T);
    LK_T = setTimeout(function () {
      api("look", { look: o }).then(function (j) { if (j._code !== 200) COMP.setState({ msg: j.error || "Не вдалося зберегти вигляд." }); })
        .catch(function () { COMP.setState({ msg: "Немає звʼязку із сервером: вигляд не збережено." }); });
    }, 350);
  };
  var BG0 = "";
  function paint(css) {                                           // фон усієї сторінки й смуга браузера на телефоні
    var bg = (String(css).match(/--bg:(#[0-9A-Fa-f]{6})/) || [])[1]; if (!bg || bg === BG0) return;
    BG0 = bg;
    document.documentElement.style.background = document.body.style.background = bg;
    document.documentElement.style.colorScheme = /color-scheme:dark/.test(css) ? "dark" : "light";
    var m = document.querySelector("meta[name=theme-color]"); if (m) m.content = bg;
    try { localStorage.setItem("zk_bg_" + NAME, bg); } catch (e) {}
  }
  try { window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", function () { if (COMP) COMP.forceUpdate(); }); } catch (e) {}

  // ─── «Google Календар» ───
  A.gc = function () { return INFO.gc; };
  A.gcDo = function (k, what, extra, set) {
    api("gcal", Object.assign({ who: k, do: what }, extra)).then(function (j) {
      if (j.gc) INFO.gc = j.gc;
      set({ busy: 0, err: j._code === 200 ? "" : j.error || "Не вдалося. Спробуйте ще раз.", cd: "" });
      if (j._code === 200) { if (what === "on") set({ open: 0, cal: "" }); if (j.msg) COMP.setState({ msg: j.msg }); }
    }).catch(function () { set({ busy: 0, err: "Немає звʼязку із сервером. Спробуйте ще раз." }); });
  };
  setInterval(function () {                                       // доступ могли закрити в Google — показуємо самі
    var g = INFO && INFO.gc, s = COMP && COMP.state.s;
    if (!g || document.hidden || (s !== "port" && s !== "nal") || !((g.me && g.me.cal) || (g.all && g.all.cal))) return;
    api("gcal", { who: s === "port" ? "me" : "all", do: "state" }).then(function (j) {
      if (j._code === 200 && JSON.stringify(j.gc) !== JSON.stringify(INFO.gc)) { INFO.gc = j.gc; COMP.forceUpdate(); }
    }).catch(function () {});
  }, 20000);

  // ─── «Telegram»: бот закладу. Ключ іде лише на сервер і назад не повертається ───
  var TG_BUSY = false;
  A.tg = function () { return INFO.tg; };
  function tgSet(g) { if (g) { INFO.tg = g; if (INFO.bot !== g.u) { INFO.bot = g.u; ntAsk({ do: "state" }); } } }
  A.tgDo = function (what, token) {
    if (TG_BUSY) return; TG_BUSY = true;
    if (what !== "off") COMP.setState({ tgTokChk: Object.assign({}, what === "link" ? COMP.state.tgTokChk : {}, { busy: 1, err: "" }) });
    api("bot", { do: what, token: token }).then(function (j) {
      TG_BUSY = false;
      if (j._code !== 200) return COMP.setState(what === "off" ? { msg: j.error || "Не вдалося. Спробуйте ще раз." } : { tgTokChk: { err: j.error || "Не вдалося. Спробуйте ще раз." } });
      tgSet(j.tg);
      if (what === "check") return COMP.setState({ tgTokChk: j.found });
      COMP.setState({ tgTokChk: null, tgTok: "", tgRepQ: false, msg: j.msg || "" });
    }).catch(function () { TG_BUSY = false; var m = "Немає звʼязку із сервером. Спробуйте ще раз."; COMP.setState(what === "off" ? { msg: m } : { tgTokChk: { err: m } }); });
  };
  var TG_N = 0;
  setInterval(function () {                                       // стан бота оновлюється сам, поки відкриті «Налаштування»
    var g = INFO && INFO.tg;
    if (!COMP || !g || TG_BUSY || document.hidden || COMP.state.s !== "nal" || (!g.u && !g.mv)) return;
    if (!(g.st === "wait" || (g.mv && g.mv.left)) && ++TG_N % 8) return;
    api("bot", { do: "state" }).then(function (j) {
      if (j._code !== 200 || TG_BUSY || JSON.stringify(j.tg) === JSON.stringify(INFO.tg)) return;
      tgSet(j.tg); COMP.forceUpdate();
    }).catch(function () {});
  }, 2500);

  // ─── «Сповіщення»: свій чат із ботом закладу; стан — на сервері ───
  var NT = { on: false, nick: "", link: "", set: [], wait: false, busy: false, err: "" }, NT_ASK = false;
  A.nt = function () { return NT; };
  function ntAsk(d, by) {
    if (NT_ASK) return; NT_ASK = true;
    api("ntf", d).then(function (r) {
      NT_ASK = false; NT.busy = false;
      if (r._code !== 200) { NT.err = r.error || "Не вдалося. Спробуйте ще раз."; return COMP.forceUpdate(); }
      var was = JSON.stringify(NT);
      NT.on = r.on; NT.nick = r.nick; NT.set = r.set;
      if (r.link) { NT.link = r.link; NT.wait = true; if (COMP.state.dev !== "pc") location.href = r.link; }
      if (r.on) { NT.wait = false; NT.link = ""; NT.err = ""; }
      else if (by && NT.wait) NT.err = "Поки не бачимо. Натисніть «Почати» в чаті з ботом і перевірте ще раз.";
      if (was !== JSON.stringify(NT)) COMP.forceUpdate();
    }).catch(function () { NT_ASK = false; NT.busy = false; if (d.do !== "state" || by) { NT.err = "Немає звʼязку із сервером. Спробуйте ще раз."; COMP.forceUpdate(); } });
  }
  A.ntDo = function (what, k, on) {
    if (what === "stop") { NT.wait = false; NT.err = ""; return COMP.forceUpdate(); }
    if (what === "link") { NT.busy = true; NT.err = ""; COMP.forceUpdate(); }
    if (what === "set") { NT.set.forEach(function (x) { if (x[0] === k) x[1] = on ? 1 : 0; }); COMP.forceUpdate(); }
    ntAsk({ do: what, k: k, on: on }, true);
  };
  setInterval(function () { if (COMP && NT.wait && !document.hidden) ntAsk({ do: "state" }); }, 2000);

  // ─── «Налаштування»: графік і правила запису ───
  function rulesLoad(S) {
    var R = INFO.rules, n = {}, k, o = S.nal || {}, h = R.lead >= 60 && R.lead % 60 === 0;
    for (k in o) n[k] = o[k];
    R.days.forEach(function (d, i) { n["d" + i] = !!d[0]; n["f" + i] = d[1]; n["t" + i] = d[2]; });
    n.ahead = String(R.ahead); n.leadU = h ? "h" : "m"; n.leadN = String(h ? R.lead / 60 : R.lead); n.cancN = String(R.cancel);
    n.stepMode = R.mode; n.stepN = String(R.step); n.gapN = String(R.gap); n.limOff = R.lim ? "no" : "yes"; n.limN = String(R.lim || 2);
    var P = R.pay;
    n.pre = P.pre; n.depkind = P.kind; n.depfix = String(P.fix); n.deppct = String(P.pct); n.payo = false;
    n.payc = !!P.card.on; n.card = P.card.num; n.cardname = P.card.name;
    [["f", "fop"], ["t", "tov"]].forEach(function (x) {
      var w = P[x[1]], k = x[1]; n["pay" + x[0]] = !!w.on; n[k + "name"] = w.name; n[k + "code"] = w.code;
      n[k + "iban"] = w.iban.replace(/(.{4})(?=.)/g, "$1 "); n[k + "purp"] = w.purp || (w.on ? "" : "Передоплата за послугу");
    });
    n.cur = R.cur; n.bmail = R.mail; n.admInt = !!R.adm.int; n.admPay = !!R.adm.pay; n.admStat = !!R.adm.stat;
    n.remOn = !!R.rem.on; n.r1On = !!R.rem.h[0][0]; n.r1H = String(R.rem.h[0][1]); n.r2On = !!R.rem.h[1][0]; n.r2H = String(R.rem.h[1][1]);
    n.fbOn = !!R.fb.on; n.fbMin = String(R.fb.min);
    n.loyOn = !!R.loy.on; n.loyT = R.loy.tiers.length ? R.loy.tiers : [[3, 5]];
    S.nal = n;
  }
  // ─── передоплати, що чекають на рішення: «Я оплатив» і повернення після скасування ───
  var PAY_BUSY = 0;
  A.payAct = function (id, d) {
    if (PAY_BUSY) return;
    PAY_BUSY = id; COMP.setState({ msg: "Зберігаю…" });
    api("pay", { id: id, do: d, by: byName() }).then(function (j) {
      PAY_BUSY = 0;
      var ok = j._code === 200;
      return reload().then(function () { COMP.setState({ msg: ok ? { ok: j.already ? "Цю оплату вже підтвердили раніше." : "Оплату підтверджено. Бот повідомить клієнта, якщо той у Telegram.",
        no: "Попросили клієнта надіслати квитанцію. Щойно надішле, вона зʼявиться тут.",
        back: "Позначено: гроші повернули.", keep: "Позначено: передоплату не повертаєте." }[d] : j.error || "Не вдалося зберегти. Спробуйте ще раз." }); });
    }).catch(function () { PAY_BUSY = 0; COMP.setState({ msg: "Немає звʼязку із сервером. Спробуйте ще раз." }); });
  };
  A.payq = function () {
    if (role() === "master") return [];
    var act = function (id, d) { return function () { A.payAct(id, d); }; };
    return ROWS.filter(function (r) { return (r.deposit || 0) > 0 && (r.status === "new" ? !r.paid && (r.pay_said || r.rec_ask) : r.refund === 1 || r.refund === 2); }).map(function (r) {
      var s = String(r.slot || ""), dt = function (s) { return (+s.slice(8, 10)) + " " + MON[+s.slice(5, 7) - 1] + ", " + s.slice(11, 16); }, w = r.status === "new", ask = w && !r.pay_said, m = uah(r.deposit);
      return { who: r.name, ttl: ask ? "чекаємо квитанцію, " + m : w ? (r.rec ? "надіслав квитанцію, " : "каже, що оплатив ") + m : r.refund === 1 ? "поверніть " + m : "скасовано запізно, передоплата " + m,
        sub: r.service + " · " + dt(s) + " · " + pretty(r.phone)
          + (ask ? " · тримаємо час до " + dt(String(r.pay_till || "")) + ((r.chat_id || 0) > 0 ? "" : ". Клієнт без Telegram: побачить прохання на сторінці, якщо вона відкрита. Краще зателефонуйте") : "")
          + (w ? "" : (r.refund === 1 ? " · скасовано вчасно" : " · повертати чи ні, вирішуєте ви") + (r.paid ? "" : " · надходження не підтверджено")),
        recCls: r.rec ? "rub" : "rub hid", recHref: BASE + "api/rec?id=" + r.id, recGo: function () {}, noCls: ask ? "rub hid" : "rub",
        yesTxt: w ? "Гроші надійшли" : "Повернув", yes: act(r.id, w ? "ok" : "back"), noTxt: w ? (r.rec ? "Попросити іншу" : "Попросити квитанцію") : "Не повертаю", no: act(r.id, w ? "no" : "keep") };
    });
  };
  A.rulesSave = function (d, key, sure, done) {
    COMP.setState({ ruBusy: true, ruFail: "" });
    api("rules", { rules: d, sure: sure }).then(function (r) {
      if (r._code === 200) { INFO = r; A.data(); return done(); }
      var st = { ruBusy: false };
      if (r.rows) {
        st.ruWarn = { key: key, t: "У новий графік не вміщається " + r.count + " " + (r.count === 1 ? "запис" : r.count < 5 ? "записи" : "записів") + ": "
          + r.rows.map(function (b) { return b.slot.slice(8, 10) + "." + b.slot.slice(5, 7) + " о " + b.slot.slice(11, 16) + " — " + b.name; }).join(", ")
          + (r.count > r.rows.length ? " та інші" : "") + (r.count === 1 ? ". Він залишиться, доки ви його не перенесете." : ". Вони залишаться, доки ви їх не перенесете.") };
      } else st.ruFail = r.error || "Не вдалося зберегти. Спробуйте ще раз.";
      COMP.setState(st);
    }).catch(function () { COMP.setState({ ruBusy: false, ruFail: "Немає звʼязку із сервером — зміни не збережено. Спробуйте ще раз." }); });
  };
  function staffVals(v, S) {
    var hid = {}; window.TEAM.forEach(function (t) { if (t._hid) hid[t.name] = 1; });
    v.team = (v.team || []).filter(function (t) { return !hid[t.plain]; });
    if (ST_BUSY && S.s === "inv") { v.sendInv = function () {}; v.sendInvTxt = "Надсилаю…"; }
  }

  function wrap(comp) {
    var orig = comp.renderVals.bind(comp);
    comp.renderVals = function () {
      var v = orig(), S = comp.state;
      // вікно кабінету на всю сторінку замість макета пристрою
      v.winCss = String(v.winCss || "").replace(/width:\d+px;flex:none;border:1px solid[^;]*;border-radius:[^;]*;/, "width:100%;min-height:100vh;border:0;border-radius:0;");
      paint(v.winCss);
      v.bodyCss = "display:flex;min-height:calc(100vh - 64px)";
      A.worksVals(v, S);
      (v.mList || []).forEach(function (m) {              // справжні мініатюри робіт у картці майстра
        var ws = (((S.prof || {})[m._nm] || {}).works) || [];
        (m.tiles || []).forEach(function (t, i) {
          var w = ws[i]; if (!w || !w.t || i > 6 || i >= m.tiles.length - 1) return;
          t.n = w.k === "video" ? "▶" : "";
          t.css = (v.cssTile || "") + (w.t2 ? "background:url(" + w.t + ") left center/50% 100% no-repeat,url(" + w.t2 + ") right center/50% 100% no-repeat;"
                                            : "background:center/cover no-repeat url(" + w.t + ");") + "color:#fff;border-style:solid;cursor:pointer;";
        });
      });
      var AV = (((S.prof || {})[v._avaWho] || {}).ava);
      if (AV && AV.src) { v.avaView = function () { LB.open([MURL(AV.src.l || AV.src.m || AV.src.s)], 0); }; v.portAvaCss = String(v.portAvaCss || "") + ";cursor:pointer"; }
      // логотип у шапці кабінету — опублікований логотип закладу (стиснутий до 96 px)
      var LG = S.pcPub && S.pcPub.logo;
      if (LG && LG.src) {
        v.hdrMark = false;
        v.hdrLogoCss = "width:30px;height:30px;flex:none;border-radius:calc(8px * var(--rk,1));background:center/contain no-repeat url(/" + NAME
          + "/site/favicon?s=96&v=l" + String(LG.id || LG.src.s || "").replace(/[^a-f0-9]/g, "").slice(0, 16) + ")";
      }
      var key = S.person ? "zap" : S.s;
      v.soonCss = LIVE[key] ? "display:none" : "border:1px dashed var(--acc,#C8A24A);border-radius:calc(12px * var(--rk,1));padding:10px 14px;margin-bottom:14px;font-size:13px;line-height:1.5;color:var(--accT,#C8A24A)";
      v.soonTxt = "Скоро. Цей розділ ще не повʼязаний з ботом: тут демо-дані, зміни не зберігаються.";
      if (v.isKilled) v.soonCss = "display:none";
      // перенести / скасувати
      if (v.p && v.p.soon) v.p.soon.forEach(function (b) {
        if (!b.id) return;
        rowActs(b);
        var bk = (window.BBASE || []).filter(function (x) { return x.id === b.id; })[0];
        b.srcTxt = bk ? bk.src : "";
        b.cancelTxt = ARM === b.id ? "Точно скасувати? Натисніть ще раз" : "Скасувати";
        b.cancelCss = "padding:6px 11px;border-radius:calc(9px * var(--rk,1));font-size:13px;cursor:pointer;"
          + (ARM === b.id ? "background:var(--badbg,#231C18);color:var(--bad,#D98A7A);border:1px solid var(--bad,#D98A7A)" : "border:1px solid var(--line,#26332C);color:var(--dim,#9AAAA1)");
        b.moveCss = "padding:6px 11px;border-radius:calc(9px * var(--rk,1));font-size:13px;cursor:pointer;border:1px solid var(--line,#26332C);color:var(--accT,#C8A24A)";
      });
      if (v.p && BYID[S.person] && BYID[S.person]._c) {
        var c = BYID[S.person]._c;
        if (!c.username && c.chat_id) {
          // ніку немає: відкриваємо чат за номером телефону (Telegram знаходить людину за ним)
          v.p.tgHref = "https://t.me/+380" + c.phone;
          v.p.tgCss = "display:inline-block;font-size:15px;margin-top:3px;color:var(--accT,#C8A24A);text-decoration:underline;text-underline-offset:3px;cursor:pointer;word-break:break-all";
          v.p.tgNo = "display:none";
        }
      }
      if (S.__err && v.kWhy !== undefined) { v.kWhy = S.__err; v.kWhyCss = "font-size:13px;line-height:1.5;color:var(--bad,#D98A7A)"; }
      if (S.__err) { v.nWhy = S.__err; v.nWhyCss = "font-size:13px;line-height:1.5;color:var(--bad,#D98A7A)"; if (v.qzSum !== undefined) v.qzSum = S.__err; }
      if (S.__busy) { v.nWhy = "Записую…"; }
      staffVals(v, S);
      // демо-заклад: власник перемикає кабінет між ролями (сервер дає рівно ті права, що й справжній людині)
      v.topCls = INFO.look ? "kdemo" : "kdemo solo";
      v.lookBtns = INFO.look ? [["owner", "Власник"], ["admin", "Адміністратор"], ["master", "Майстер"]].map(function (x) {
        return { n: x[1], cls: INFO.look === x[0] ? "lkb on" : "lkb", pick: function () {
          if (INFO.look !== x[0]) api("as", { role: x[0] }).then(function (r) { if (r._code === 200) location.reload(); else COMP.setState({ msg: r.error || "Не вдалося." }); }); } };
      }) : [];
      v.logout = function () { api("logout", {}).then(function () { location.replace("/" + NAME + "/vkhid"); }); };
      v.siteHref = INFO.site;
      v.bizLink = location.host + INFO.site;
      // що зараз видно в полях «Вмісту» — щоб перше фото збереглось разом із цими текстами, навіть якщо їх ще не міняли
      if (v.pc_name !== undefined) {
        PCKEYS.forEach(function (k) { PCVIEW[k] = v["pc_" + k] || ""; });
        PCVIEW.faq = (v.pcFaq || []).map(function (f) { return { q: f.q, a: f.a }; });
        PCVIEW.logo = v.pcLogo ? 1 : 0;
      }
      if (v.pcBarCss !== undefined) pageBar(v);
      if (window.SYM !== "₴") CURWALK(v, 0);
      v.pcPinTxt = "Поставити за адресою"; v.pcPinGo = PIN.go;
      v.pcPinHint = PIN.msg || "Перетягніть мітку або натисніть на карті там, де вхід. Клієнти побачать її на карті Google.";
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
    function dev() { var w = window.innerWidth; return w >= 1000 ? "pc" : w >= 620 ? "tab" : "phone"; }
    comp.state.dev = dev();
    comp.state.hl = false;
    comp.state.look = INFO.skin || null; comp.state.skin0 = INFO.skin0;
    window.addEventListener("resize", function () { var d = dev(); if (d !== comp.state.dev) comp.setState({ dev: d }); });
    wrap(comp);
    if (PAGE0) applyPage(PAGE0, comp);
    A.portLoad(comp);
    teamLoad(comp.state);
    rulesLoad(comp.state);
    ntAsk({ do: "state" });
    // після оновлення сторінки — той самий розділ і вкладка
    var VK = "zk_view_" + NAME;
    try { var V0 = JSON.parse(sessionStorage.getItem(VK) || "null"); if (V0 && V0.s && JSON.stringify(window.MENUS[role()]).indexOf('"' + ({ inv: "team", invd: "team", nov: "zap", nk: "kli" }[V0.s] || V0.s) + '"') > 0) { comp.state.s = V0.s === "invd" ? "team" : V0.s; if (V0.stab) comp.state.stab = V0.stab; if (V0.s === "stat" && role() === "admin" && !INFO.rules.adm.stat) comp.state.s = "zap"; if (V0.s === "port") { comp.state.view = null; comp.state.edit = null; } } } catch (e) {}
    var ss = comp.setState.bind(comp);
    comp.setState = function (p, cb) {
      if (p && staffAct(p)) return;
      ss(p, cb);
      if (p && (p.s !== undefined || p.stab !== undefined)) {
        try { sessionStorage.setItem(VK, JSON.stringify({ s: comp.state.s, stab: comp.state.stab })); } catch (e) {}
      }
      if (p && (p.pcDraft !== undefined || p.fph !== undefined || p.pub !== undefined || p.lookT !== undefined || p.tpl !== undefined
        || p.th !== undefined || p.acc !== undefined || p.rad !== undefined || p.fnt !== undefined || p.cov !== undefined || p.svcph !== undefined)) saveSoon();
      A.portChanged(p);
      if (p && (p.cat !== undefined || p.svc !== undefined || p.mast !== undefined)) teamSave();
    };
    var tpl = document.createElement("div");
    tpl.innerHTML = document.getElementById("tpl").innerHTML;
    DCMount(document.getElementById("app"), tpl, comp);
  }

  api("me").then(function (j) {
    if (j._code !== 200) {
      throw new Error(j.error || "Сервер відповів: " + j._code);
    }
    INFO = j;
    return Promise.all([reload(), api("page").then(function (p) { if (p._code === 200) PAGE0 = p; })]).then(start);
  }).catch(function (e) {
    // показуємо саму причину: так її видно без консолі браузера
    var why = String((e && (e.stack || e.message)) || e).slice(0, 600).replace(/</g, "&lt;");
    var net = e && e.name === "TypeError" && /fetch/i.test(String(e.message));
    document.getElementById("app").innerHTML = "<div style='padding:40px;font-family:sans-serif;color:#E8E3D8;line-height:1.5'>"
      + (net ? "Немає звʼязку із сервером. Оновіть сторінку." : "Кабінет не відкрився через помилку на сторінці. Надішліть цей текст розробнику:")
      + "<pre style='white-space:pre-wrap;font-size:12px;opacity:.8;margin-top:12px'>" + why + "</pre></div>";
  });
})();
