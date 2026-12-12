/* GreenField - online / offline indicator.
   navigator.onLine only says "a network card is connected" (Wi-Fi with no internet still reads true),
   so we also ping our own tiny /healthz endpoint. Shows a green pill when the server answers,
   a red pill (and a thin red strip) when it does not. */
(function () {
  'use strict';
  var pill = document.getElementById('netPill');
  if (!pill) return;
  var txt = pill.querySelector('.net-txt');
  var L = {
    online: pill.getAttribute('data-online') || 'Online',
    offline: pill.getAttribute('data-offline') || 'Offline',
    checking: pill.getAttribute('data-checking') || 'Checking…',
    back: pill.getAttribute('data-back') || 'Back online'
  };
  var state = '', timer = null, busy = false, backTimer = null, wasOffline = false;

  function set(next, label) {
    if (state === next && !label) return;
    var was = state;
    state = next;
    pill.setAttribute('data-state', next);
    if (txt) txt.textContent = label || L[next];
    pill.setAttribute('title', L[next]);
    document.documentElement.setAttribute('data-net', next);
    try { window.dispatchEvent(new CustomEvent('gf:net', { detail: { state: next } })); } catch (e) { /* old browser */ }
    if (next === 'offline') wasOffline = true;
    if (next === 'online' && wasOffline) {
      wasOffline = false;
      if (txt) txt.textContent = L.back;
      clearTimeout(backTimer);
      backTimer = setTimeout(function () { if (state === 'online' && txt) txt.textContent = L.online; }, 2600);
    }
  }

  function ping() {
    if (busy) return Promise.resolve();
    if (navigator.onLine === false) { set('offline'); return Promise.resolve(); }
    busy = true;
    var ctl = typeof AbortController === 'function' ? new AbortController() : null;
    var t = setTimeout(function () { if (ctl) ctl.abort(); }, 5000);
    return fetch('/healthz?_=' + Date.now(), { cache: 'no-store', credentials: 'omit', signal: ctl ? ctl.signal : undefined })
      .then(function (r) { set(r && r.ok ? 'online' : 'offline'); })
      .catch(function () { set('offline'); })
      .then(function () { clearTimeout(t); busy = false; });
  }

  function schedule() {
    clearTimeout(timer);
    if (document.hidden) return;                                 // no pings while the tab is in the background
    timer = setTimeout(function () { ping().then(schedule); }, state === 'offline' ? 6000 : 30000);
  }

  window.addEventListener('offline', function () { set('offline'); schedule(); });
  window.addEventListener('online', function () { set('checking'); ping().then(schedule); });
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) { ping().then(schedule); } else { clearTimeout(timer); }
  });
  pill.addEventListener('click', function () { set('checking'); ping().then(schedule); });

  set(navigator.onLine === false ? 'offline' : 'online');      // instant first paint; the ping confirms
  ping().then(schedule);
})();
