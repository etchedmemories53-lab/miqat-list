/* Service worker for the personal pages only (served at /my/sw.js, so its scope is /my/).
 * The public calendar pages are not controlled by this worker and behave exactly as before.
 *
 * - Offline: network first (always fresh when online), falling back to the last copy.
 *   Personal data itself lives in IndexedDB and is never put in this cache.
 * - Push: a "wake" push carries NO text. The worker reads the reminders saved on this
 *   device, shows the ones that are due, and records them so nothing shows twice.
 *   "miqaat" / "announcement" pushes carry public text and are shown as-is.
 */
const CACHE = "mm-personal-v2";
const PAGES = ["/my/", "/my/calendar", "/my/notes", "/my/reminders", "/my/ask", "/my/settings"];
const PRECACHE = PAGES.concat([
  "/static/style.css",
  "/static/tokens.css",
  "/static/theme.js",
  "/static/city.js",
  "/static/plugins.js",
  "/static/vendor/dexie-4.4.7.min.js",
  "/static/vendor/qrcode-generator-2.0.4.js",
  "/static/personal/db.js",
  "/static/personal/cal.js",
  "/static/personal/reminders.js",
  "/static/personal/sync.js",
  "/static/personal/common.js",
  "/static/personal/my.js",
  "/static/personal/calendar.js",
  "/static/personal/notes.js",
  "/static/personal/reminders-ui.js",
  "/static/personal/assistant.js",
  "/static/personal/ask.js",
  "/static/personal/settings.js",
  "/static/icon.svg",
  "/static/icon-192.png",
  "/static/favicon-32.png",
]);

importScripts("/static/vendor/dexie-4.4.7.min.js", "/static/personal/db.js", "/static/personal/cal.js", "/static/personal/reminders.js");

self.addEventListener("install", (event) => {
  // One missing file must not stop the worker from installing.
  event.waitUntil(caches.open(CACHE)
    .then((c) => Promise.all(PRECACHE.map((u) => c.add(u).catch(() => null))))
    .then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith("mm-personal-") && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

function cacheable(url) {
  return url.origin === self.location.origin &&
    (url.pathname.startsWith("/my/") || url.pathname.startsWith("/static/") || url.pathname === "/api/v1/misri/months");
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (!cacheable(url)) return;  // other API calls and pages: straight to the network
  event.respondWith(
    fetch(req)
      .then((resp) => {
        if (resp.ok) {
          const copy = resp.clone();
          caches.open(CACHE).then((c) => c.put(req, copy));
        }
        return resp;
      })
      .catch(() => caches.match(req, { ignoreSearch: url.pathname.startsWith("/my/") }).then((hit) => hit || Response.error()))
  );
});

// ---------------------------------------------------------------- notifications

function show(it) {
  const url = it.kind === "event" ? "/my/calendar#event=" + it.ref_id : "/my/reminders";
  return self.registration.showNotification(it.title, {
    body: it.body, tag: it.key, icon: "/static/icon-192.png", badge: "/static/favicon-32.png", data: { url },
  });
}

function dueFromDevice() {
  const store = self.MMPersonal.store();
  return self.MMCal.load(store).catch(() => null)
    .then(() => self.MMReminders.notifyDue(store, show));
}

self.addEventListener("push", (event) => {
  let msg = {};
  try { msg = event.data ? event.data.json() : {}; } catch (e) { msg = {}; }
  if (msg.t === "miqaat" || msg.t === "announcement") {
    event.waitUntil(self.registration.showNotification(String(msg.title || "Mumineen Miqats").slice(0, 120), {
      body: String(msg.body || "").slice(0, 300), icon: "/static/icon-192.png", badge: "/static/favicon-32.png",
      tag: msg.t + ":" + (msg.title || ""), data: { url: msg.url && msg.url.startsWith("/") ? msg.url : "/" },
    }));
    return;
  }
  // "wake": work out what's due from this device's own reminders
  event.waitUntil(dueFromDevice().then((shown) => {
    if (shown && shown.length) return null;
    return self.registration.getNotifications().then((open) => {
      // Skip the fallback only if a REMINDER is already showing (e.g. an open page showed it);
      // an old announcement or miqaat notice left in the tray must not silence a reminder.
      if (open.some((n) => !/^(announcement|miqaat):/.test(n.tag || ""))) return null;
      return self.registration.showNotification("Mumineen Miqats", {
        body: "You have a reminder - open to see it.", icon: "/static/icon-192.png", tag: "mm-wake", data: { url: "/my/reminders" },
      });
    });
  }).catch(() => self.registration.showNotification("Mumineen Miqats", {
    body: "You have a reminder - open to see it.", icon: "/static/icon-192.png", tag: "mm-wake", data: { url: "/my/reminders" },
  })));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/my/";
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((wins) => {
    for (const w of wins) {
      if (new URL(w.url).pathname === new URL(url, self.location.origin).pathname && "focus" in w) return w.focus();
    }
    return self.clients.openWindow(url);
  }));
});
