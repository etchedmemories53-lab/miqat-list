/* Offline support for the personal pages only (served at /my/sw.js, so its scope is /my/).
 * The public calendar pages are not controlled by this worker and behave exactly as before.
 *
 * Strategy: network first (always fresh when online), falling back to the last copy
 * when offline. Personal data itself lives in IndexedDB and is never cached here.
 */
const CACHE = "mm-personal-v1";
const PRECACHE = [
  "/my/",
  "/static/style.css",
  "/static/tokens.css",
  "/static/theme.js",
  "/static/city.js",
  "/static/vendor/dexie-4.4.7.min.js",
  "/static/personal/db.js",
  "/static/personal/my.js",
  "/static/icon.svg",
  "/static/favicon-32.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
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
    (url.pathname.startsWith("/my/") || url.pathname.startsWith("/static/"));
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (!cacheable(url)) return;  // API calls, other pages: straight to the network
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
