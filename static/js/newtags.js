/* GreenField: the green "New" pills.
 * When the page you opened has something new (the server marks <body data-new-screen="...">), tell the server once
 * that you have looked at it, so the pill in the menu goes away and does not come back after a reload.
 * The pills inside the page stay until you reload, so you can still find the new part.
 */
(function () {
  'use strict';
  var b = document.body, screen = b && b.getAttribute('data-new-screen');
  if (!screen || !window.fetch) return;
  var sent = false;
  function mark() {
    if (sent) return;
    sent = true;
    fetch('/api/new-seen', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-GF-Fetch': '1' },
      body: JSON.stringify({ screen: screen })
    }).then(function (r) { return r.ok ? r.json() : null; }).then(function (j) {
      if (j && j.ok) {
        document.querySelectorAll('[data-new-nav]').forEach(function (el) {
          if (el.getAttribute('data-new-nav') === screen) el.remove();
        });
      } else { sent = false; }
    }).catch(function () { sent = false; });          // offline: try again next time the screen is opened
  }
  function whenSeen() {
    if (document.visibilityState === 'visible') { setTimeout(mark, 1200); return; }
    document.addEventListener('visibilitychange', function once() {
      if (document.visibilityState === 'visible') { document.removeEventListener('visibilitychange', once); setTimeout(mark, 1200); }
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', whenSeen); else whenSeen();
})();
