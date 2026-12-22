/* GreenField alerts: a red badge (and a short chime) on the Admin link when somebody asks for Pro, and on the Plans link
 * when the owner has switched Pro on for you.
 * - Asks only this site's own /api/notify (counts about YOU, never other people's details), about every 8 seconds
 *   while the page is visible (every 30 s after 5 quiet minutes), and once when you come back to the tab.
 * - The chime plays only when the number went UP since this browser last looked, never just because you opened a page,
 *   and only after you have clicked or tapped the page once (browsers block sound before that).
 * - "Alert sound" can be switched off on the Plans page; the choice stays on this device.
 */
(function () {
  'use strict';
  var FAST = 8000, SLOW = 30000;       // while you are using the page / after 5 quiet minutes
  var uid = (document.querySelector('meta[name="gf-uid"]') || {}).content || '';
  if (!uid) return;
  var lang = (document.querySelector('meta[name="gf-lang"]') || {}).content === 'bn' ? 'bn' : 'en';
  var T = {
    en: { admin: function (n) { return '🔔 ' + n + ' Pro request' + (n === 1 ? '' : 's') + ' waiting'; },
          user: '🎉 Your Pro plan is on. See the Plans page.',
          aria: function (n) { return n + ' new'; } },
    bn: { admin: function (n) { return '🔔 ' + n + 'টি Pro অনুরোধ অপেক্ষায়'; },
          user: '🎉 আপনার Pro প্ল্যান চালু হয়েছে। Plans পাতা দেখুন।',
          aria: function (n) { return n + 'টি নতুন'; } }
  }[lang];
  var KA = 'gf_n_admin_' + uid, KU = 'gf_n_user_' + uid, KS = 'gf_sound';
  var baseTitle = document.title, ctx = null, delay = FAST, timer = null, busy = false, lastSig = null, liveBusy = false, lastTouch = Date.now();

  function get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
  function set(k, v) { try { localStorage.setItem(k, String(v)); } catch (e) {} }
  function soundOn() { return get(KS) !== '0'; }

  // Browsers allow sound only after a click, tap or key press: make the audio context then.
  function unlock() {
    try {
      var AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!ctx) ctx = new AC();
      if (ctx.state === 'suspended') ctx.resume();
    } catch (e) {}
  }
  ['pointerdown', 'keydown', 'touchstart'].forEach(function (ev) { window.addEventListener(ev, unlock, { passive: true }); });

  function chime() {
    if (!soundOn() || !ctx || ctx.state !== 'running') return;
    try {
      var t0 = ctx.currentTime;
      [[880, 0], [1175, 0.16]].forEach(function (n) {           // two soft notes, quiet on purpose
        var o = ctx.createOscillator(), g = ctx.createGain();
        o.type = 'sine'; o.frequency.value = n[0];
        g.gain.setValueAtTime(0.0001, t0 + n[1]);
        g.gain.exponentialRampToValueAtTime(0.09, t0 + n[1] + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, t0 + n[1] + 0.32);
        o.connect(g); g.connect(ctx.destination);
        o.start(t0 + n[1]); o.stop(t0 + n[1] + 0.35);
      });
    } catch (e) {}
  }

  function toast(msg) {
    var t = document.createElement('div');
    t.textContent = msg; t.setAttribute('role', 'status');
    t.style.cssText = 'position:fixed;right:16px;top:72px;background:#1B5E20;color:#fff;padding:11px 16px;border-radius:12px;z-index:9999;max-width:86vw;font-size:14px;box-shadow:0 6px 20px rgba(0,0,0,.35)';
    document.body.appendChild(t); setTimeout(function () { t.remove(); }, 6000);
  }

  function badge(link, n) {
    var b = link.querySelector('.nav-badge');
    if (!n) { if (b) b.remove(); return; }
    if (!b) {
      b = document.createElement('span'); b.className = 'nav-badge'; b.setAttribute('role', 'status');
      link.appendChild(b);
    }
    b.textContent = n > 9 ? '9+' : String(n);
    b.setAttribute('aria-label', T.aria(n));
  }
  function paint(a, u) {
    document.querySelectorAll('[data-notify="admin"]').forEach(function (l) { badge(l, a); });
    document.querySelectorAll('[data-notify="plans"]').forEach(function (l) { badge(l, u); });
    var hb = document.getElementById('hamburgerBtn');            // phones: the menu is closed, so mark the menu button too
    if (hb) {
      var d = hb.querySelector('.hb-dot');
      if (a + u > 0 && !d) { d = document.createElement('span'); d.className = 'hb-dot'; hb.appendChild(d); }
      else if (a + u === 0 && d) d.remove();
    }
    document.title = (a + u > 0 ? '(' + (a + u) + ') ' : '') + baseTitle;
  }

  function poll() {
    if (busy || document.hidden || navigator.onLine === false) return;
    busy = true;
    fetch('/api/notify', { credentials: 'same-origin', headers: { 'Accept': 'application/json' }, cache: 'no-store' })
      .then(function (r) {
        var ct = r.headers.get('content-type') || '';
        if (r.status === 429) { delay = Math.min(delay * 2, 300000); throw new Error('slow'); }
        if (!r.ok || ct.indexOf('json') < 0) throw new Error('not now');
        delay = (Date.now() - lastTouch > 300000) ? SLOW : FAST; return r.json();
      })
      .then(function (j) {
        var a = j.admin == null ? 0 : (j.admin | 0), u = j.unread | 0;
        var pa = get(KA), pu = get(KU);
        var ring = false;
        if (j.admin != null && pa !== null && a > Number(pa)) { toast(T.admin(a)); ring = true; }
        if (pu !== null && u > Number(pu)) { toast(T.user); ring = true; }
        set(KA, a); set(KU, u);
        paint(a, u);
        if (ring) chime();
        if (j.sig && lastSig !== null && j.sig !== lastSig) refreshLive();
        if (j.sig) lastSig = j.sig;
      })
      .catch(function () {})
      .then(function () { busy = false; schedule(); });
  }
  // Live update: when something that this page shows has changed, fetch the page again and swap only the marked
  // [data-live] blocks. No full reload, nothing you are typing is touched.
  function refreshLive() {
    var regs = document.querySelectorAll('[data-live]');
    if (!regs.length || liveBusy) return;
    liveBusy = true;
    fetch(location.pathname + location.search, { credentials: 'same-origin', cache: 'no-store', headers: { 'Accept': 'text/html', 'X-GF-Live': '1' } })
      .then(function (r) {
        var ct = r.headers.get('content-type') || '';
        if (!r.ok || r.redirected || ct.indexOf('html') < 0) throw new Error('not now');
        return r.text();
      })
      .then(function (html) {
        var doc = new DOMParser().parseFromString(html, 'text/html');
        regs.forEach(function (el) {
          var fresh = doc.querySelector('[data-live="' + el.getAttribute('data-live') + '"]');
          if (!fresh) return;
          var a = document.activeElement;
          if (a && el.contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)) return;   // never disturb typing
          fresh.querySelectorAll('script').forEach(function (x) { x.remove(); });
          var wasOpen = !!el.querySelector('details[open]');
          el.replaceChildren.apply(el, Array.prototype.map.call(fresh.childNodes, function (c) { return document.importNode(c, true); }));
          if (wasOpen) { var d = el.querySelector('details'); if (d) d.open = true; }
          el.classList.add('gf-live-flash'); setTimeout(function () { el.classList.remove('gf-live-flash'); }, 1400);
        });
      })
      .catch(function () {})
      .then(function () { liveBusy = false; clearTimeout(timer); timer = setTimeout(poll, 700); });   // the page may have cleared a notice: re-check at once
  }
  ['pointerdown', 'keydown', 'touchstart'].forEach(function (ev) { document.addEventListener(ev, function () { lastTouch = Date.now(); }, { passive: true }); });

  function schedule() { clearTimeout(timer); timer = setTimeout(poll, delay); }

  // "Alert sound" switch on the Plans page
  var sw = document.getElementById('gfSoundToggle');
  if (sw) {
    sw.checked = soundOn();
    sw.addEventListener('change', function () { set(KS, sw.checked ? '1' : '0'); if (sw.checked) { unlock(); setTimeout(chime, 60); } });
  }

  document.addEventListener('visibilitychange', function () { if (!document.hidden) poll(); });
  window.addEventListener('online', function () { setTimeout(poll, 1000); });
  poll();
})();
