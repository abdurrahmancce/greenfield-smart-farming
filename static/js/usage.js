/* GreenField: how long each page is really used (for the owner's "who uses what" page).
 * Counts a second only while the page is visible AND the person touched the screen in the last minute, so a tab left
 * open all night adds nothing. Every ~30 s it tells the server the page address and the seconds. Nothing typed on the
 * page is read or sent. Fails quietly when offline.
 */
(function () {
  'use strict';
  var b = document.body, section = b && b.getAttribute('data-gf-section');
  if (!section || !window.fetch) return;
  var IDLE_MS = 60000, FLUSH_MS = 30000, TICK_MS = 5000;
  var lastTouch = Date.now(), acc = 0, viewSent = false, timer = null;
  ['mousemove', 'keydown', 'scroll', 'touchstart', 'click'].forEach(function (ev) {
    window.addEventListener(ev, function () { lastTouch = Date.now(); }, { passive: true });
  });
  function visible() { return document.visibilityState === 'visible'; }
  function send(keep) {
    var secs = Math.min(35, Math.round(acc)), view = viewSent ? 0 : 1;
    if (!secs && !view) return;
    if (view && !visible()) return;                       // a page opened in a background tab is not "used" yet
    acc = Math.max(0, acc - secs); viewSent = true;
    try {
      fetch('/api/usage', {
        method: 'POST', credentials: 'same-origin', keepalive: !!keep,
        headers: { 'Content-Type': 'application/json', 'X-GF-Fetch': '1' },
        body: JSON.stringify({ path: location.pathname + location.search, section: section, secs: secs, view: view })
      }).catch(function () {});
    } catch (e) { /* ignore */ }
  }
  setInterval(function () {
    if (visible() && Date.now() - lastTouch < IDLE_MS) acc += TICK_MS / 1000;
  }, TICK_MS);
  timer = setInterval(function () { send(false); }, FLUSH_MS);
  document.addEventListener('visibilitychange', function () { if (!visible()) send(true); });
  window.addEventListener('pagehide', function () { send(true); });
  function first() { setTimeout(function () { send(false); }, 1500); }
  if (visible()) first();
  else document.addEventListener('visibilitychange', function once() {
    if (visible()) { document.removeEventListener('visibilitychange', once); first(); }
  });
})();
