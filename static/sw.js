/* GreenField Service Worker v7
 *
 * Served from /sw.js (site root) so it really controls every page.
 *  - Pages: network first, but if the server is slow (Render free tier waking up)
 *    or offline, the last saved copy of that page is shown instead.
 *  - Static files + CDN fonts/icons/libraries: stale-while-revalidate.
 *  - /offline is pre-cached and used when nothing else is available.
 *  - Saved pages are wiped on logout so the next person never sees them.
 */
const VERSION = 'v9';
const STATIC = 'gf-static-' + VERSION;
const PAGES = 'gf-pages-' + VERSION;
const SLOW_MS = 3500;               // after this, prefer the saved copy of a page
const bc = ('BroadcastChannel' in self) ? new BroadcastChannel('gf-sw') : null;

const PRECACHE = [
  '/offline',
  '/static/css/style.css',
  '/static/js/app.js',
  '/static/js/offline-sync.js',
  '/static/js/ui.js',
  '/static/js/updates.js',
  '/static/vendor/fontawesome/css/all.min.css',
  '/static/vendor/fontawesome/webfonts/fa-solid-900.woff2',
  '/static/manifest.json',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
];

self.addEventListener('install', e => {
  e.waitUntil(
    caches.open(STATIC)
      .then(c => Promise.all(PRECACHE.map(u => c.add(u).catch(() => null))))
  );
  self.skipWaiting();
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== STATIC && k !== PAGES).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

const cacheable = res => res && res.ok && res.type !== 'opaqueredirect' && !res.redirected;

async function handleNavigation(req) {
  const url = new URL(req.url);

  // Logging out / signing in / registering: forget every saved page so one person's
  // private pages can never be shown to the next person using this browser.
  if (['/logout', '/login', '/register', '/forgot-password', '/resend-verification'].includes(url.pathname)) {
    await caches.delete(PAGES);
    return fetch(req).catch(() => caches.match('/offline'));
  }
  // Never keep account pages / downloads in the offline cache.
  if (url.pathname.startsWith('/verify-email/') || url.pathname.startsWith('/reset-password/') || url.pathname.startsWith('/account') || url.pathname.startsWith('/sensors/') || url.pathname === '/profile') {
    return fetch(req).catch(() => caches.match('/offline'));
  }

  const pages = await caches.open(PAGES);
  let saved = await pages.match(req);
  if (saved) {                                       // saved copies expire after 12 hours
    const at = Number(saved.headers.get('x-gf-saved-at') || 0);
    if (!at || Date.now() - at > 12 * 3600 * 1000) { await pages.delete(req); saved = undefined; }
  }

  const network = fetch(req).then(res => {
    // The server sent us to the login page => the session is over: drop every saved page.
    if (res.redirected && new URL(res.url).pathname === '/login') { caches.delete(PAGES); return res; }
    if (cacheable(res) && url.pathname !== '/offline') {
      const h = new Headers(res.headers); h.set('x-gf-saved-at', String(Date.now()));
      res.clone().blob().then(b => pages.put(req, new Response(b, { status: res.status, statusText: res.statusText, headers: h })));
    }
    return res;
  });

  if (!saved) {
    // Nothing saved yet: wait for the server; only if it is unreachable show the offline page.
    return network.catch(() => caches.match('/offline'));
  }

  // We have a saved copy: use it if the network fails or is slow.
  return new Promise(resolve => {
    let done = false;
    const finish = r => { if (!done) { done = true; resolve(r); } };
    const timer = setTimeout(() => {
      if (!done) {
        bc && bc.postMessage({ type: 'stale', path: url.pathname });
        finish(saved);
        // keep waiting in the background; tell the page when fresh data is ready
        network.then(res => { if (cacheable(res)) bc && bc.postMessage({ type: 'fresh', path: url.pathname }); })
               .catch(() => {});
      }
    }, SLOW_MS);
    network.then(res => { clearTimeout(timer); finish(res); })
           .catch(() => { clearTimeout(timer); bc && bc.postMessage({ type: 'offline', path: url.pathname }); finish(saved); });
  });
}

async function staleWhileRevalidate(req) {
  const cache = await caches.open(STATIC);
  const cached = await cache.match(req);
  const refresh = fetch(req).then(res => {
    if (res && (res.ok || res.type === 'opaque')) cache.put(req, res.clone());
    return res;
  }).catch(() => null);
  return cached || (await refresh) || new Response('', { status: 504, statusText: 'Offline' });
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  const same = url.origin === self.location.origin;

  if (req.mode === 'navigate') {
    e.respondWith(handleNavigation(req));
    return;
  }
  if (same) {
    if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/avatar/') ||
        url.pathname === '/healthz' || url.pathname === '/sw.js') return;     // always live
    if (url.pathname.startsWith('/static/')) { e.respondWith(staleWhileRevalidate(req)); return; }
    return;
  }
  if (url.hostname === 'challenges.cloudflare.com') return;            // the robot check must always be the live script
  // Cross-origin libraries, fonts, map tiles-free: cache CSS/JS/fonts only
  if (['style', 'script', 'font'].includes(req.destination)) {
    e.respondWith(staleWhileRevalidate(req));
  }
});


// ── Push alerts (rain / storm / disease risk) ─────────────────────
self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) { d = { title: 'GreenField', body: e.data ? e.data.text() : '' }; }
  e.waitUntil(self.registration.showNotification(d.title || 'GreenField', {
    body: d.body || '', tag: d.tag || 'gf-alert', icon: '/static/icons/icon-192.png',
    badge: '/static/icons/icon-192.png', data: { url: d.url || '/dashboard' }
  }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || '/dashboard';
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
    for (const c of list) { if ('focus' in c) { c.navigate(url); return c.focus(); } }
    return self.clients.openWindow(url);
  }));
});
