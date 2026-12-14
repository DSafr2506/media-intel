// The build supplies a versioned allowlist. Never cache navigations or user requests.
const scope = self.registration.scope;
const prefix = "media-intel-static:" + scope + ":";
const cacheName = prefix + BUILD_VERSION;
const files = new Set(STATIC_FILES.map(path => new URL(path, scope).href));

self.addEventListener("install", event => {
  event.waitUntil(caches.open(cacheName).then(cache => cache.addAll([...files])));
});
self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(k => k.startsWith(prefix) && k !== cacheName).map(k => caches.delete(k)));
    await self.clients.claim();
  })());
});
self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET") return;
  if (files.has(request.url)) {
    event.respondWith(caches.open(cacheName).then(async cache => (await cache.match(request)) || fetch(request)));
  } else if (request.mode === "navigate" && request.url === scope) {
    event.respondWith(fetch(request).catch(async () => {
      const cache = await caches.open(cacheName);
      return (await cache.match(new URL("offline.html", scope).href)) || Response.error();
    }));
  }
});
