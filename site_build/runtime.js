/* Мінімальний рушій для сторінок zapys, зроблених у форматі .dc.html.
   Підтримує те, що використовують сторінки закладів:
   {{шлях}} у тексті й атрибутах, <sc-if value>, <sc-for list as>,
   onClick / onChange / onKeyDown / onInput, ref, class DCLogic зі state / setState.
   Після кожного setState дерево будується заново й накладається на живе (зберігає фокус і курсор). */
(function () {
  "use strict";
  function get(scope, path) {
    path = path.trim();
    if (path === "true") return true;
    if (path === "false") return false;
    if (/^-?\d+(\.\d+)?$/.test(path)) return +path;
    var parts = path.split("."), v = scope[parts[0]];
    for (var i = 1; i < parts.length && v != null; i++) v = v[parts[i]];
    return v;
  }
  var WHOLE = /^\s*\{\{\s*([^}]+?)\s*\}\}\s*$/;
  var ANY = /\{\{\s*([^}]+?)\s*\}\}/g;
  function interp(str, scope) {
    return str.replace(ANY, function (_, p) { var v = get(scope, p); return v == null || v === false ? "" : String(v); });
  }
  function DCLogic(props) { this.props = props || {}; this.state = {}; }
  DCLogic.prototype.setState = function (patch, cb) {
    var p = typeof patch === "function" ? patch(this.state) : patch;
    for (var k in p) this.state[k] = p[k];
    if (this.__app) this.__app.schedule(cb);
  };
  DCLogic.prototype.forceUpdate = function (cb) { if (this.__app) this.__app.schedule(cb); };
  window.DCLogic = DCLogic;

  var EV = { onclick: "click", onchange: "input", oninput: "input", onkeydown: "keydown", onblur: "blur", onfocus: "focus", onsubmit: "submit" };

  function build(tpl, scope, out, refs) {
    for (var n = tpl.firstChild; n; n = n.nextSibling) {
      if (n.nodeType === 3) { out.appendChild(document.createTextNode(interp(n.nodeValue, scope))); continue; }
      if (n.nodeType !== 1) continue;
      var tag = n.tagName.toLowerCase();
      if (tag === "sc-if") {
        var m = WHOLE.exec(n.getAttribute("value") || "");
        if (m && get(scope, m[1])) build(n, scope, out, refs);
        continue;
      }
      if (tag === "sc-for") {
        var lm = WHOLE.exec(n.getAttribute("list") || ""), as = n.getAttribute("as") || "item";
        var list = lm ? get(scope, lm[1]) : null;
        if (list && list.length) for (var i = 0; i < list.length; i++) {
          var s = Object.create(scope); s[as] = list[i]; s.$index = i;
          build(n, s, out, refs);
        }
        continue;
      }
      var real = tag.indexOf("x-") === 0 ? tag.slice(2) : tag;
      var el = n.namespaceURI === "http://www.w3.org/2000/svg" ? document.createElementNS(n.namespaceURI, n.tagName) : document.createElement(real);
      el.__h = null;
      for (var a = 0; a < n.attributes.length; a++) {
        var at = n.attributes[a], name = at.name, val = at.value, low = name.toLowerCase();
        if (EV[low]) {
          var hm = WHOLE.exec(val), fn = hm ? get(scope, hm[1]) : null;
          if (typeof fn === "function") { (el.__h || (el.__h = {}))[EV[low]] = fn; }
          continue;
        }
        if (low === "ref") { var rm = WHOLE.exec(val), r = rm ? get(scope, rm[1]) : null; if (r) { el.setAttribute("data-dcref", String(refs.length)); refs.push(r); } continue; }
        if (low.indexOf("hint-") === 0) continue;
        var wm = WHOLE.exec(val);
        if (wm) {
          var v = get(scope, wm[1]);
          if (v === false || v == null) continue;
          if (low === "value" && (tag === "input" || tag === "textarea" || tag === "select")) { el.__value = String(v); continue; }
          if (typeof v === "boolean") { el.setAttribute(name, ""); continue; }
          el.setAttribute(name, String(v)); continue;
        }
        var sv = val.indexOf("{{") >= 0 ? interp(val, scope) : val;
        if (low === "value" && (tag === "input" || tag === "textarea")) { el.__value = sv; continue; }
        el.setAttribute(name, sv);
      }
      if (tag === "textarea" && el.__value == null) { el.__value = interp(n.textContent || "", scope); }
      else if (tag !== "textarea") build(n, scope, el, refs);
      out.appendChild(el);
    }
  }
  // накладання нового дерева на живе
  function morph(live, fresh) {
    var a = live.firstChild, b = fresh.firstChild;
    while (b) {
      var nextB = b.nextSibling;
      if (!a) { live.appendChild(b); b = nextB; continue; }
      if (a.nodeType === b.nodeType && (a.nodeType === 3 || (a.tagName === b.tagName))) {
        if (a.nodeType === 3) { if (a.nodeValue !== b.nodeValue) a.nodeValue = b.nodeValue; }
        else if (a.id && a.id === b.id && b.hasAttribute("data-own")) { /* вузол живе своїм життям (карта) */ }
        else { patchEl(a, b); morph(a, b); }
        a = a.nextSibling;
      } else {
        live.insertBefore(b, a);
      }
      b = nextB;
    }
    while (a) { var nx = a.nextSibling; live.removeChild(a); a = nx; }
  }
  function patchEl(a, b) {
    var i, at;
    for (i = a.attributes.length - 1; i >= 0; i--) { at = a.attributes[i].name; if (!b.hasAttribute(at)) a.removeAttribute(at); }
    for (i = 0; i < b.attributes.length; i++) { at = b.attributes[i]; if (a.getAttribute(at.name) !== at.value) a.setAttribute(at.name, at.value); }
    a.__h = b.__h;
    a.__value = b.__value;
  }
  function setValues(root) {
    var all = root.querySelectorAll("input,textarea,select");
    for (var i = 0; i < all.length; i++) {
      var el = all[i];
      if (el.__value != null && el.value !== el.__value) el.value = el.__value;
    }
  }

  function mount(root, tpl, comp) {
    var app = { pending: false, cbs: [] };
    comp.__app = app;
    function render() {
      app.pending = false;
      var vals = comp.renderVals(), refs = [];
      var frag = document.createElement("div");
      build(tpl, vals, frag, refs);
      if (!root.firstChild) { while (frag.firstChild) root.appendChild(frag.firstChild); }
      else { morph(root, frag); }
      setValues(root);
      refs.forEach(function (r, k) { var el = root.querySelector('[data-dcref="' + k + '"]'); if (typeof r === "function") r(el); else if (r && typeof r === "object") r.current = el; });
      var cbs = app.cbs; app.cbs = []; cbs.forEach(function (f) { f(); });
    }
    // після накладання refs мають вказувати на живі елементи: шукаємо за порядком
    app.schedule = function (cb) { if (cb) app.cbs.push(cb); if (!app.pending) { app.pending = true; Promise.resolve().then(render); } };
    ["click", "input", "keydown", "blur", "focus", "submit"].forEach(function (type) {
      root.addEventListener(type, function (e) {
        var t = e.target;
        while (t && t !== root) {
          if (t.__h && t.__h[type]) { t.__h[type].call(null, e); if (type !== "click" || true) return; }
          t = t.parentNode;
        }
      }, type === "blur" || type === "focus");
    });
    render();
    if (comp.componentDidMount) comp.componentDidMount();
    return app;
  }
  window.DCMount = mount;
})();
