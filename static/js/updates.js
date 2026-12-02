/* GreenField - Updates page (tabs, filter, order) and the "What's new" pop-up. No inline code (strict CSP). */
(function () {
  'use strict';

  /* ── "What's new" pop-up ─────────────────────────────────────── */
  var overlay = document.getElementById('whatsNew');
  if (overlay) {
    var dialog = overlay.querySelector('[role="dialog"]');
    var opener = document.activeElement;
    var marked = false;
    var markSeen = function () {
      if (marked) return; marked = true;
      try {
        fetch('/api/updates/seen', { method: 'POST', credentials: 'same-origin', keepalive: true,
                                      headers: { 'X-GF-Fetch': '1' } }).catch(function () {});
      } catch (e) { /* the pop-up simply shows again next time */ }
    };
    var close = function () {
      markSeen();
      overlay.hidden = true;
      document.body.classList.remove('wn-open');
      if (opener && opener.focus) { try { opener.focus(); } catch (e) {} }
    };
    var focusables = function () {
      return Array.prototype.slice.call(dialog.querySelectorAll('a[href],button:not([disabled])'));
    };
    overlay.hidden = false;
    document.body.classList.add('wn-open');
    var ok = document.getElementById('wnOk');
    (ok || dialog).focus();

    document.getElementById('wnClose').addEventListener('click', close);
    ok.addEventListener('click', close);
    document.getElementById('wnAll').addEventListener('click', markSeen);          // then the link opens the full list
    overlay.addEventListener('mousedown', function (e) { if (e.target === overlay) close(); });
    document.addEventListener('keydown', function (e) {
      if (overlay.hidden) return;
      if (e.key === 'Escape') { e.preventDefault(); close(); return; }
      if (e.key === 'Tab') {                                                         // keep keyboard focus inside the dialog
        var f = focusables(); if (!f.length) return;
        var first = f[0], last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });
  }

  /* ── Updates page ────────────────────────────────────────────── */
  var root = document.querySelector('[data-upd]');
  if (!root) return;
  var tabs = Array.prototype.slice.call(root.querySelectorAll('.upd-tab'));
  tabs.forEach(function (tab) {
    tab.addEventListener('click', function () { select(tab); });
    tab.addEventListener('keydown', function (e) {                                  // arrow keys move between tabs
      var i = tabs.indexOf(tab), n = null;
      if (e.key === 'ArrowRight') n = tabs[(i + 1) % tabs.length];
      if (e.key === 'ArrowLeft') n = tabs[(i - 1 + tabs.length) % tabs.length];
      if (n) { e.preventDefault(); select(n); n.focus(); }
    });
  });
  function select(tab) {
    tabs.forEach(function (t) {
      var on = t === tab;
      t.setAttribute('aria-selected', on ? 'true' : 'false');
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute('aria-controls')).hidden = !on;
    });
  }

  var list = document.getElementById('updList');
  var note = document.getElementById('updNote');
  var chips = Array.prototype.slice.call(root.querySelectorAll('.upd-chip'));
  var order = document.getElementById('updOrder');
  var orderLabel = document.getElementById('updOrderLabel');
  var filter = 'all', newestFirst = false;

  function refresh() {
    var shown = 0;
    Array.prototype.forEach.call(list.children, function (li) {
      var ok = filter === 'all' || li.getAttribute('data-tag') === filter;
      li.hidden = !ok; if (ok) shown++;
    });
    list.classList.toggle('rev', newestFirst);
    orderLabel.textContent = newestFirst ? 'Newest first' : 'Oldest first';
    order.setAttribute('aria-pressed', newestFirst ? 'true' : 'false');
    note.textContent = shown + (shown === 1 ? ' update' : ' updates') + ', ' + (newestFirst ? 'newest' : 'oldest') + ' first.';
  }
  chips.forEach(function (c) {
    c.addEventListener('click', function () {
      filter = c.getAttribute('data-filter');
      chips.forEach(function (x) { x.setAttribute('aria-pressed', x === c ? 'true' : 'false'); });
      refresh();
    });
  });
  order.addEventListener('click', function () { newestFirst = !newestFirst; refresh(); });
})();
