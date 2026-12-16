// The server prefixes this script with the public shell URLs and their digest.
const prefix = "yoomly-shell-";
const cacheName = prefix + shell.revision;

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(cacheName);
    await cache.addAll(shell.urls.map((url) => new Request(url, { cache: "reload", redirect: "error" })));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys
      .filter((key) => key.startsWith(prefix) && key !== cacheName)
      .map((key) => caches.delete(key)));
    // Make the first visit available offline without reloading a live draft.
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || !shell.urls.includes(url.pathname)) return;

  // Prefer current files online. Never store visited URLs, queries or responses
  // from the API. Even an offline navigation with a query uses the plain root.
  event.respondWith(fetch(request).catch(async (error) => {
    const cached = await caches.match(url.pathname, { cacheName });
    if (!cached) throw error;
    return cached;
  }));
});
