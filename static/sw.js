// Pass-through service worker for standalone PWA installability (zero stale caching).
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {
  // Always let the network handle API, sandbox sessions, and assets directly.
});
