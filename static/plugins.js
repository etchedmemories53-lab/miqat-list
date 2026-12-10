/* Sponsored suggestion cards ("plugins") under chat answers.
 *
 * MMPlugins.card(suggestion) -> a DOM element (link to the sponsor, counted anonymously).
 * MMPlugins.match(text)      -> Promise of one suggestion or null, matched ON THIS DEVICE
 *                               against the public list from /api/v1/plugins. Used by the
 *                               personal assistant so personal notes never leave the device.
 */
(function (global) {
  "use strict";

  var catalog = null;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function card(s) {
    if (!s || !s.url || !s.message) return null;
    var a = el("a", "plugin-card");
    a.href = s.url;
    a.dataset.track = "click_plugin_" + s.sponsor_id;
    var external = !/^https?:\/\//.test(s.url) || s.url.indexOf(location.origin) !== 0;
    if (external) { a.target = "_blank"; a.rel = "noopener sponsored"; }
    a.appendChild(el("span", "plugin-label", s.label || "Sponsored"));
    var body = el("span", "plugin-body");
    if (s.logo_url) {
      var img = el("img", "plugin-logo");
      img.src = s.logo_url; img.alt = ""; img.loading = "lazy";
      body.appendChild(img);
    }
    var text = el("span", "plugin-text");
    text.appendChild(el("b", null, s.sponsor_name || ""));
    text.appendChild(el("span", null, s.message));
    body.appendChild(text);
    a.appendChild(body);
    a.appendChild(el("span", "plugin-cta", (s.cta || "Learn more") + " →"));
    return a;
  }

  function load(endpoint) {
    if (!catalog) {
      catalog = fetch(endpoint || "/api/v1/plugins").then(function (r) { return r.ok ? r.json() : { suggestions: [] }; })
        .then(function (d) { return d.suggestions || []; })
        .catch(function () { catalog = null; return []; });
    }
    return catalog;
  }

  function esc(w) { return w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/[\s-]+/g, "[\\s-]+"); }

  function match(text, endpoint) {
    text = String(text || "");
    return load(endpoint).then(function (list) {
      var bySponsor = {};
      list.forEach(function (s) {
        var words = (s.words || []).filter(Boolean);
        if (!words.length) return;
        var rx = new RegExp("(^|[^a-z0-9])(" + words.map(esc).join("|") + ")(?![a-z0-9])", "i");
        if (rx.test(text)) (bySponsor[s.sponsor_id] = bySponsor[s.sponsor_id] || []).push(s);
      });
      var ids = Object.keys(bySponsor);
      if (!ids.length) return null;
      var rows = bySponsor[ids[Math.floor(Math.random() * ids.length)]];
      return rows[Math.floor(Math.random() * rows.length)];
    });
  }

  /** Tell the server a card was shown (anonymous count for the sponsor's report). */
  function shown(s) {
    if (s && navigator.sendBeacon) navigator.sendBeacon("/api/v1/t", "plugin_" + s.sponsor_id);
  }

  global.MMPlugins = { card: card, match: match, shown: shown };
})(window);
