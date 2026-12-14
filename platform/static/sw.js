/* Service worker: оболочка приложения. Статика — сеть с fallback в кэш, API — только сеть. */
const CACHE = "fin-resultat-20261213-ai-org-devices";
const SHELL = [
  "/",
  "/login",
  "/static/styles.css?v=20261207-accounts",
  "/static/ai-org.css?v=20261213-ai-org",
  "/static/ai-org.js?v=20261213-ai-org",
  "/static/app.js?v=20261213-ai-org-devices",
  "/static/login.js?v=20261213-devices",
  "/static/manifest.webmanifest",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/apple-touch-icon.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return; // только сеть, без кэша

  if (url.pathname.startsWith("/static/") || url.pathname === "/manifest.webmanifest") {
    event.respondWith(
      fetch(req, { cache: "no-store" }).then((res) => {
        const copy = res.clone();
        caches.open(CACHE).then((cache) => cache.put(req, copy));
        return res;
      }).catch(() => caches.match(req).then((cached) => cached || caches.match("/login")))
    );
    return;
  }

  if (req.mode === "navigate") {
    event.respondWith(
      fetch(req).catch(() => caches.match("/").then((cached) => cached || caches.match("/login")))
    );
  }
});
