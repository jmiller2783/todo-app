// Service Worker — caches the app shell so it loads instantly
// and works even with a slow connection.

const CACHE = 'todo-v1';

// Files that make up the "app shell" (the UI itself, not data)
const SHELL = ['/', '/static/manifest.json', '/static/icon.svg'];

// Cache app shell on install
self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE).then(cache => cache.addAll(SHELL))
  );
  self.skipWaiting();
});

// Clean up old caches when a new version activates
self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))
    )
  );
  self.clients.claim();
});

// Network-first for API calls (always fresh data),
// cache-first for everything else (fast load)
self.addEventListener('fetch', event => {
  if (event.request.url.includes('/api/')) {
    // API: always go to network, don't cache responses
    return;
  }
  event.respondWith(
    caches.match(event.request).then(cached => cached || fetch(event.request))
  );
});
