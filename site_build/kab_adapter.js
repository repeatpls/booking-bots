/* Кабінет працівників на справжніх даних бота.
   Вигляд і логіка — з дизайну кабінету ЛЕЗО. Записи, клієнти, майстри, послуги й графік — з бази бота.
   Додати / перенести / скасувати — запит на сервер; бот повідомить групу й клієнта.
   Розділи, які ще не повʼязані з ботом, позначені «скоро». */
(function () {
  "use strict";
  var BASE = location.pathname.replace(/\/?$/, "/");            // /<заклад>/kabinet/
  var NAME = BASE.split("/")[1];
  var INFO = null, ROWS = [], COMP = null, PAGE0 = null;
  var LIVE = { zap: 1, kli: 1, nov: 1, nk: 1, stor: 1 };                            // що вже працює по-справжньому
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
  var SRCN = { bot: "прийшов через Телеграм-бот", site: "прийшов через сторінку закладу", manual: "записали вручну" };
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
      var src = p._c && SRCN[p._c.source] ? SRCN[p._c.source] : "";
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


  // ─── «Сторінка закладу»: чернетка на сервері, одна публікація для «Вмісту» і «Вигляду» ───
  var SRV = { dirty: false, fresh: true }, MEDIA = {}, SENT = "", SAVE_T = null, SAVING = null, PG_MSG = "";
  var MURL = function (fn) { return "/" + NAME + "/site/m/" + fn; };
  var urlOf = function (m) { if (!m || !m.src) return ""; var u = MURL(m.src.m || m.src.l || m.src.s); MEDIA[u] = m; return u; };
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
    var S = COMP.state, pc = S.pcDraft || S.pcPub, ph = S.fph || window.PHOTO0 || {};
    if (!pc) return null;
    var med = function (u, def) { return !u ? "none" : MEDIA[u] ? MEDIA[u] : null; };   // null — фото з дизайну
    var o = {}; PCKEYS.forEach(function (k) { o[k] = pc[k] || ""; });
    o.faq = pc.faq || []; o.logo = pc.logo === 1 ? 1 : (pc.logo && pc.logo.src ? pc.logo : null);
    o.hero = med(ph.hero); o.heroPos = ph.heroPos || "center";
    o.detail = med(ph.detail); o.detailPos = ph.detailPos || "center";
    o.gal = (ph.gal || []).map(function (u) { return MEDIA[u]; }).filter(Boolean);
    o.tpl = +(S.tpl || (S.pub && S.pub.tpl) || window.TPL_DEF || 1);
    return o;
  }
  function saveNow() {
    var d = toServer(); if (!d) return Promise.resolve();
    var j = JSON.stringify(d); if (j === SENT) return SAVING || Promise.resolve();
    SENT = j;
    SAVING = api("page", { draft: d }).then(function (r) {
      if (r._code === 200) { SRV.dirty = r.dirty; SRV.fresh = false; }
      else PG_MSG = r.error || "Не вдалося зберегти чернетку.";
      SAVING = null; if (COMP) COMP.forceUpdate();
    }).catch(function () { SAVING = null; PG_MSG = "Немає звʼязку із сервером — зміни не збережені."; COMP.forceUpdate(); });
    return SAVING;
  }
  function saveSoon() { clearTimeout(SAVE_T); SAVE_T = setTimeout(saveNow, 600); }
  function applyPage(st, comp) {
    SRV.dirty = st.dirty; SRV.fresh = st.fresh;
    if (st.fresh) return;                                     // нічого не збережено — показуємо тексти дизайну
    var pub = st.pub || st.draft;
    comp.state.pcPub = pcFrom(pub);
    comp.state.pcDraft = st.dirty ? pcFrom(st.draft) : null;
    comp.state.fph = phFrom(st.draft);
    comp.state.tpl = st.draft.tpl || 1;
    SENT = JSON.stringify(st.draft);
  }
  function upload(file, kind) {
    return fetch(BASE + "api/media?kind=" + kind, { method: "POST", body: file, credentials: "same-origin",
      headers: { "Content-Type": file.type || "application/octet-stream" } })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { j._code = r.status; return j; }); });
  }
  A.upPhoto = function (file, minW, done, err) {
    if (!/^image\//.test(file.type || "")) return err("Це не фото. Оберіть JPG, PNG або WEBP.");
    if (file.size > 15 * 1024 * 1024) return err("Файл більший за 15 МБ. Оберіть інше фото.");
    err("Завантажую фото…");
    upload(file, "gal").then(function (j) {
      if (j._code !== 200) return err(j.error || "Не вдалося завантажити фото.");
      if (j.w < minW) return err("Фото замале: " + j.w + " px завширшки, а треба від " + minW + " px — інакше на компʼютері воно буде розмитим.");
      done(urlOf(j), j.w, j.h); saveSoon();
    }).catch(function () { err("Немає звʼязку із сервером."); });
  };
  function pageBar(v) {
    var dirty = SRV.dirty || !!SAVE_T && SENT !== JSON.stringify(toServer());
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
        SRV.dirty = false; PG_MSG = ""; dPub();
        COMP.setState({ pcPub: COMP.state.pcDraft || COMP.state.pcPub, pcDraft: null, pcMsg: "Опубліковано. Сторінка вже показує нове." });
      });
    };
    v.pcUndo = function () {
      clearTimeout(SAVE_T); SAVE_T = null;
      api("undo", {}).then(function (r) {
        if (r._code !== 200) return;
        dUndo(); applyPage(r, COMP); SENT = JSON.stringify(r.draft);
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
          // ніку немає: відкриваємо чат за номером телефону (Telegram знаходить людину за ним)
          v.p.tgHref = "https://t.me/+380" + c.phone;
          v.p.tgCss = "display:inline-block;font-size:15px;margin-top:3px;color:var(--accT,#C8A24A);text-decoration:underline;text-underline-offset:3px;cursor:pointer;word-break:break-all";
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
      if (v.pcBarCss !== undefined) pageBar(v);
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
    if (PAGE0) applyPage(PAGE0, comp);
    var ss = comp.setState.bind(comp);
    comp.setState = function (p, cb) {
      ss(p, cb);
      if (p && (p.pcDraft !== undefined || p.fph !== undefined || p.pub !== undefined || p.lookT !== undefined || p.tpl !== undefined)) saveSoon();
    };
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
