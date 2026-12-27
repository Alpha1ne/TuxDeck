// TuxDeck service worker. It exists only so the app can be installed and its
// shell (page, styles, scripts, icons) opens when the network is down.
// It never touches live data: only plain GET requests for "/" and "/static/..."
// on this same origin are cached. WebSockets (/ws, /term, /2fa), /metrics and
// everything else go straight to the network and are never stored.
const CACHE = "tuxdeck-shell-v1";

self.addEventListener("install", (event) => { self.skipWaiting(); });

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()));
});

function cacheable(request) {
  if (request.method !== "GET") return false;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return false;
  return url.pathname === "/" || url.pathname.startsWith("/static/");
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (!cacheable(request)) return;           // not ours: the browser handles it normally
  event.respondWith(
    fetch(request).then((response) => {
      if (response.ok) {
        const copy = response.clone();
        caches.open(CACHE).then((cache) => cache.put(request, copy));
      }
      return response;
    }).catch(() => caches.match(request).then((hit) => hit || new Response(
      "TuxDeck cannot reach the server right now.", {status: 503, headers: {"Content-Type": "text/plain"}}))));
});
