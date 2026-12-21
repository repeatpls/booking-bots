/* Кабінет працівників на справжніх даних бота.
   Вигляд і логіка — з дизайну кабінету ЛЕЗО. Записи, клієнти, майстри, послуги й графік — з бази бота.
   Додати / перенести / скасувати — запит на сервер; бот повідомить групу й клієнта.
   Розділи, які ще не повʼязані з ботом, позначені «скоро». */
(function () {
  "use strict";
  var BASE = location.pathname.replace(/\/?$/, "/");            // /<заклад>/kabinet/
  var NAME = BASE.split("/")[1];
  var INFO = null, ROWS = [], COMP = null;
  var LIVE = { zap: 1, kli: 1, nov: 1, nk: 1 };                            // що вже працює по-справжньому
  var MON = ["січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня", "листопада", "грудня"];
  var DAYS = ["Понеділок", "Вівторок", "Середа", "Четвер", "Пʼятниця", "Субота", "Неділя"];
  function api(p, body) {
    var o = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), credentials: "same-origin" }
                 : { credentials: "same-origin" };
    return fetch(BASE + "api/" + p, o).then(function (r) {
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
    var r = store("zk_role_" + NAME) || "owner";
    if (r !== "owner" && !(INFO.masters || []).some(function (m) { return m.id === r; })) r = "owner";
    return r;
  }
  function masterById(id) { return (INFO.masters || []).filter(function (m) { return m.id === id; })[0] || null; }
  function short(nm) { return String(nm || "").split(" ")[0]; }

  // клієнти — з бази клієнтів сервера (одна картка на номер); записи бота → формат дизайну
  var CLIENTS = [], BYID = {};
  var SRCN = { bot: "Телеграм-бот", site: "Сторінка закладу", manual: "Записали вручну" };
  function bookSrc(r) {
    if (r.source === "сайт") return "Записався сам на сайті";
    if (!r.source && (r.chat_id || 0) > 0) return "Записався сам у боті";
    return "Додав" + (r.source ? " " + r.source : "") + " у кабінеті";
  }
  function build() {
    var T = today(), people = {}, list = [], neg = 0;
    BYID = {};
    CLIENTS.forEach(function (c) {
      var p = { id: c.id, name: c.name || "Клієнт", sex: c.sex === "ж" ? "ж" : "ч", phone: pretty(c.phone),
        insta: c.ig ? "@" + c.ig : "—", tg: c.username ? "@" + c.username : (c.chat_id ? "Є в боті" : "—"),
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
      var past = d < T, priceN = num(r.price);
      var st, b;
      if (past) { st = "візит відбувся"; b = 3; p.visits++; p.spentN += priceN; if (!p.lastIso || d > p.lastIso) p.lastIso = d; }
      else if (r.paid) { st = "оплачено"; b = 0; }
      else if ((r.deposit || 0) > 0) { st = "чекає оплату"; b = 1; }
      else { st = "підтверджено"; b = 0; }
      if (!p.firstIso || d < p.firstIso) p.firstIso = d;
      list.push({ id: r.id, d: d, t: t, p: p.id, what: r.service || "", m: m, sum: priceN ? uah(priceN) : (r.price || "—"),
                  st: st, b: b, src: bookSrc(r), com: r.comment || "", rec: null });
    });
    var P = Object.keys(people).map(function (k) {
      var p = people[k], f = p.firstIso.split("-"), l = p.lastIso.split("-");
      p.first = p.firstIso ? (+f[2]) + " " + MON[+f[1] - 1] + " " + f[0] : "—";
      p.last = p.lastIso ? (+l[2]) + " " + MON[+l[1] - 1] : "ще не був";
      if (p.lastIso) p.ago = Math.round((new Date(T) - new Date(p.lastIso)) / 864e5);
      p.spent = uah(p.spentN); p.dep = uah(0);
      var src = p._c && SRCN[p._c.source] ? "прийшов через " + SRCN[p._c.source] : "";
      p.tag = [p.visits ? p.visits + " " + (p.visits === 1 ? "візит" : p.visits < 5 ? "візити" : "візитів") : "новий",
               p.mst.length ? "ходить до " + p.mst.join(", ") : "", src].filter(Boolean).join(" · ");
      return p;
    });
    return { B: list, P: P };
  }

  var A = window.__A = {
    live: true,
    role: function () { var r = role(); return r === "owner" ? "owner" : "master"; },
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
      window.HOURS0 = DAYS.map(function (n, i) { return [n, INFO.from, INFO.to, INFO.workdays.indexOf(i) >= 0 ? 1 : 0]; });
      var W = {};
      ms.forEach(function (m) {
        var f = hh(m.from || INFO.from), t = hh(m.to || INFO.to);
        W[m.short] = { d: wd(m.workdays), h: [f, t], hrs: t - f };
      });
      window.WORK = W;
      window.HISTSVC = {};
      window.MST = ms.map(function (m) {
        var svc = INFO.services.filter(function (s) { return m.services[s.id] !== undefined; })
          .map(function (s) { var p = num(m.services[s.id]) || num(s.price); return [s.name, s.minutes, uah(p)]; });
        var d = wd(m.workdays), on = DAYS.filter(function (_, i) { return d[i]; }).map(function (n) { return n.slice(0, 2); });
        return { id: m.id, name: m.name, role: m.role || "Майстер", years: "", hours: on.join(", ") + " " + (m.from || INFO.from) + "–" + (m.to || INFO.to),
                 ig: "", tg: "", phone: "", spec: m.role || "", vis: true, bio: "", works: 0, svc: svc };
      });
      var owner = { name: "Власник", sex: "ч", role: "owner", st: "active", seen: "зараз у системі", mail: "", phone: "" };
      window.TEAM = [owner].concat(ms.map(function (m) {
        return { name: m.name, sex: "ч", role: "master", st: "active", was: "", mail: "", phone: "" };
      }));
      var r = role(), me = masterById(r);
      window.WHO = r === "owner" ? { name: "Власник", sex: "ч", key: "owner", m: null }
                                 : { name: me.name, sex: "ч", key: "master", m: me.short };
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
                   day: o.day, time: o.time, comment: o.com || "", deposit: o.dep || 0, paid: !!o.paid, by: byName() }).then(function (j) {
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
  function byName() { var r = role(); return r === "owner" ? "Власник" : (masterById(r) || {}).name || "Майстер"; }
  function reload() {
    var T = today();
    return api("rows?a=" + shift(T, -180) + "&b=" + shift(T, 120)).then(function (j) {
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

  function wrap(comp) {
    var orig = comp.renderVals.bind(comp);
    comp.renderVals = function () {
      var v = orig(), S = comp.state;
      // вікно кабінету на всю сторінку замість макета пристрою
      v.winCss = String(v.winCss || "").replace(/width:\d+px;flex:none;border:1px solid[^;]*;border-radius:[^;]*;/, "width:100%;min-height:100vh;border:0;border-radius:0;");
      v.bodyCss = "display:flex;min-height:calc(100vh - 64px)";
      var key = S.person ? "zap" : S.s;
      v.soonCss = LIVE[key] ? "display:none" : "border:1px dashed var(--acc,#C8A24A);border-radius:calc(12px * var(--rk,1));padding:10px 14px;margin-bottom:14px;font-size:13px;line-height:1.5;color:var(--accT,#C8A24A)";
      v.soonTxt = "Скоро. Цей розділ ще не повʼязаний з ботом: тут демо-дані, зміни не зберігаються.";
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
          v.p.tgHref = "tg://user?id=" + c.chat_id;
          v.p.tgCss = "display:inline-block;margin-top:9px;border:1px solid var(--line,#26332C);border-radius:calc(9px * var(--rk,1));padding:7px 11px;font-size:13px;color:var(--accT,#C8A24A);text-decoration:none;cursor:pointer";
          v.p.tgNo = "display:none";
        }
      }
      if (S.__err && v.kWhy !== undefined) { v.kWhy = S.__err; v.kWhyCss = "font-size:13px;line-height:1.5;color:var(--bad,#D98A7A)"; }
      if (S.__err) { v.nWhy = S.__err; v.nWhyCss = "font-size:13px;line-height:1.5;color:var(--bad,#D98A7A)"; if (v.qzSum !== undefined) v.qzSum = S.__err; }
      if (S.__busy) { v.nWhy = "Записую…"; }
      // вхід і демо-ролі
      var r = role();
      v.demoRoles = [{ id: "owner", n: "Власник" }].concat((INFO.masters || []).map(function (m) { return { id: m.id, n: m.name }; }))
        .map(function (o) {
          return { n: o.n, css: chip(o.id === r), pick: function () { store("zk_role_" + NAME, o.id); location.reload(); } };
        });
      v.logout = function () { api("logout", {}).then(function () { location.reload(); }); };
      v.siteHref = INFO.site;
      v.bizLink = location.host + INFO.site;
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
    if (INFO.bot) comp.state.tgb = { u: INFO.bot, n: INFO.business };   // бот уже підключений
    window.addEventListener("resize", function () { var d = dev(); if (d !== comp.state.dev) comp.setState({ dev: d }); });
    wrap(comp);
    var tpl = document.createElement("div");
    tpl.innerHTML = document.getElementById("tpl").innerHTML;
    DCMount(document.getElementById("app"), tpl, comp);
  }

  function gate(msg) {
    // не ввійшли: показуємо, як увійти (бот — з публічної сторінки закладу)
    fetch("/" + NAME + "/site/info").then(function (r) { return r.json(); }).catch(function () { return {}; }).then(function (j) {
      var bot = j.bot ? "<a href='https://t.me/" + j.bot + "' style='color:#234E7A;font-weight:600'>@" + j.bot + "</a>" : "боту закладу";
      document.getElementById("app").innerHTML =
        "<div style='min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;background:#DCDDD8;font-family:Commissioner,system-ui,sans-serif;color:#1E2427'>"
        + "<div style='max-width:420px;background:#F6F6F3;border-radius:16px;padding:28px'>"
        + "<div style='font-size:22px;font-weight:700;margin-bottom:10px'>Кабінет закладу" + (j.business ? " «" + j.business + "»" : "") + "</div>"
        + (msg ? "<p style='color:#9E2B1F;line-height:1.5'>" + msg + "</p>" : "")
        + "<p style='line-height:1.6'>Щоб увійти, напишіть " + bot + " команду <b>/kabinet</b> — бот надішле посилання для входу.</p></div></div>";
    });
  }

  api("me").then(function (j) {
    if (j._code !== 200) {
      return gate(/[?&]e=1/.test(location.search) ? "Посилання вже використане або застаріло. Попросіть нове." : "");
    }
    INFO = j;
    return reload().then(start);
  }).catch(function (e) {
    // показуємо саму причину: так її видно без консолі браузера
    var why = String((e && (e.stack || e.message)) || e).slice(0, 600).replace(/</g, "&lt;");
    var net = e && e.name === "TypeError" && /fetch/i.test(String(e.message));
    document.getElementById("app").innerHTML = "<div style='padding:40px;font-family:sans-serif;color:#E8E3D8;line-height:1.5'>"
      + (net ? "Немає звʼязку із сервером. Оновіть сторінку." : "Кабінет не відкрився через помилку на сторінці. Надішліть цей текст розробнику:")
      + "<pre style='white-space:pre-wrap;font-size:12px;opacity:.8;margin-top:12px'>" + why + "</pre></div>";
  });
})();
