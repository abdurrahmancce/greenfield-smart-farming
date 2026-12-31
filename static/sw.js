/* GreenField Service Worker v16
 *
 * Served from /sw.js (site root) so it really controls every page.
 *  - Pages: network first, but if the server is slow (Render free tier waking up)
 *    or offline, the last saved copy of that page is shown instead.
 *  - Static files + CDN fonts/icons/libraries: stale-while-revalidate.
 *  - /offline is pre-cached and used when nothing else is available.
 *  - Saved pages are wiped on logout (and when the language changes) so the next person never sees them.
 *  - A saved page older than 12 h is NOT thrown away: it is used when the network is down (up to 30 days),
 *    otherwise a farmer who opens the app the next morning without signal would see nothing.
 *  - The app asks us to save the main pages in the background while online ('warm'), so they open offline
 *    even if the farmer never visited them.
 */
const VERSION = 'v22';
const STATIC = 'gf-static-' + VERSION;
const PAGES = 'gf-pages-' + VERSION;
const SLOW_MS = 3500;               // after this, prefer the saved copy of a page (if it is under 12 h old)
const FRESH_MS = 12 * 3600 * 1000;  // a copy younger than this may replace a slow network
const MAX_OFFLINE_MS = 30 * 24 * 3600 * 1000;   // a copy is kept this long for use when there is no network at all
const WARM_OK = ['/dashboard','/farms','/notes','/growth','/irrigation','/expenses','/market','/calendar','/forecast',
                 '/planner','/weather','/analytics','/disease','/fertilizer','/poultry','/livestock','/updates'];
// Poultry batch pages (one per batch and tab) are saved too, so a farmer can open a batch and write the day's record with no signal.
const POULTRY_OK = /^\/(poultry|livestock)(\/\d{1,9}(\?tab=(overview|daily|money|health|weights))?)?$/;
const bc = ('BroadcastChannel' in self) ? new BroadcastChannel('gf-sw') : null;

const PRECACHE = [
  '/offline',
  '/static/css/style.css',
  '/static/js/app.js',
  '/static/js/offline-sync.js',
  '/static/js/offline-warm.js',
  '/static/js/newtags.js',
  '/static/js/net-status.js',
  '/static/js/notify.js',
  '/static/js/ui.js',
  '/static/js/updates.js',
  '/static/vendor/fontawesome/css/all.min.css',
  '/static/vendor/fontawesome/webfonts/fa-solid-900.woff2',
  '/static/manifest.json',
  '/static/icons/icon-192.png',
  '/static/img/logo-mark-128.png',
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
  if (url.pathname.startsWith('/set-language/')) await caches.delete(PAGES);   // saved pages are in the old language
  // Never keep account pages / downloads in the offline cache.
  if (url.pathname.startsWith('/verify-email/') || url.pathname.startsWith('/reset-password/') || url.pathname.startsWith('/account') || url.pathname.startsWith('/sensors/') || url.pathname === '/profile') {
    return fetch(req).catch(() => caches.match('/offline'));
  }

  const pages = await caches.open(PAGES);
  let saved = await pages.match(req, { ignoreVary: true });
  let fresh = false;
  if (saved) {
    const at = Number(saved.headers.get('x-gf-saved-at') || 0);
    const age = Date.now() - at;
    if (!at || age > MAX_OFFLINE_MS) { await pages.delete(req); saved = undefined; }
    else fresh = age <= FRESH_MS;                    // an older copy is only used if the network is down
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

  // We have a saved copy: use it if the network fails (always) or is slow (only while it is fresh).
  return new Promise(resolve => {
    let done = false;
    const finish = r => { if (!done) { done = true; resolve(r); } };
    const timer = !fresh ? null : setTimeout(() => {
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
  // A versioned URL (?v=...) that was never cached: wait for the network (it is the NEW file); only when the
  // network is gone fall back to an older copy of the same file, so the app still opens offline.
  return cached || (await refresh) || (await cache.match(req, { ignoreSearch: true })) || new Response('', { status: 504, statusText: 'Offline' });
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



// ── Background saving of the main pages (so they open with no signal) ──
self.addEventListener('message', e => {
  const d = e.data || {};
  if (d.type !== 'warm' || !Array.isArray(d.urls)) return;
  const urls = d.urls.filter(u => typeof u === 'string' && (WARM_OK.includes(u) || POULTRY_OK.test(u))).slice(0, 60);       // only our own known pages, never anything the page sends
  e.waitUntil((async () => {
    const pages = await caches.open(PAGES);
    let saved = 0;
    for (const u of urls) {
      try {
        const res = await fetch(new Request(u, { credentials: 'same-origin' }));
        if (res.redirected && new URL(res.url).pathname === '/login') break;      // not signed in: stop
        if (!cacheable(res)) continue;
        const h = new Headers(res.headers); h.set('x-gf-saved-at', String(Date.now()));
        const b = await res.blob();
        await pages.put(new Request(u), new Response(b, { status: res.status, statusText: res.statusText, headers: h }));
        saved++;
      } catch (_) { break; }                                       // network gone: try again next time
    }
    bc && bc.postMessage({ type: 'warmed', count: saved });
  })());
});

// ── Push alerts (rain / storm / disease risk) ─────────────────────
self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) { d = { title: 'GreenField', body: e.data ? e.data.text() : '' }; }
  e.waitUntil(self.registration.showNotification(d.title || 'GreenField', {
    body: d.body || '', tag: d.tag || 'gf-alert', icon: '/static/icons/icon-192.png',
    badge: '/static/icons/badge-96.png', data: { url: d.url || '/dashboard' }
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
