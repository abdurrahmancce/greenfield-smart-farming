/* GreenField: save the main pages for offline use.
 * While the phone is online and the user is signed in, ask the service worker (at most once every 3 hours,
 * and never on Data Saver) to save the pages below. Nothing is sent anywhere: it only re-downloads this site's own pages.
 */
(function () {
  'use strict';
  var uid = (document.querySelector('meta[name="gf-uid"]') || {}).content || '';
  if (!uid || !('serviceWorker' in navigator)) return;
  var KEY = 'gf_warm_' + uid, EVERY = 3 * 3600 * 1000;
  var PAGES = ['/dashboard', '/farms', '/notes', '/growth', '/irrigation', '/expenses', '/market', '/calendar',
               '/forecast', '/planner', '/weather', '/analytics', '/disease', '/fertilizer', '/poultry', '/livestock', '/updates'];
  function due() { try { return Date.now() - Number(localStorage.getItem(KEY) || 0) > EVERY; } catch (e) { return true; } }
  function run() {
    if (navigator.onLine === false || !due()) return;
    if (navigator.connection && navigator.connection.saveData) return;
    navigator.serviceWorker.ready.then(function (reg) {
      var w = navigator.serviceWorker.controller || reg.active;
      if (!w) return;
      w.postMessage({ type: 'warm', urls: PAGES });
      try { localStorage.setItem(KEY, String(Date.now())); } catch (e) {}
    }).catch(function () {});
  }
  // Poultry batches: opening the list or a batch while online saves every tab of the open batches (at most every 10 minutes),
  // so the daily record can be written in the shed with no signal (entries wait on the phone and sync later).
  var PKEY = 'gf_warm_pl_' + uid, TABS = ['overview', 'daily', 'money', 'health', 'weights'];
  function groupUrls(elId, base) {
    var el = document.getElementById(elId); if (!el) return [];
    var ids = (el.getAttribute('data-ids') || '').split(',').filter(function (x) { return /^\d{1,9}$/.test(x); }).slice(0, 8), out = [];
    ids.forEach(function (id) { out.push(base + id); TABS.forEach(function (t) { out.push(base + id + '?tab=' + t); }); });
    return out;
  }
  function runPoultry() {
    var urls = groupUrls('gf-poultry-ids', '/poultry/').concat(groupUrls('gf-livestock-ids', '/livestock/'));
    if (!urls.length || navigator.onLine === false) return;
    try { if (Date.now() - Number(localStorage.getItem(PKEY) || 0) < 600000) return; } catch (e) {}
    if (navigator.connection && navigator.connection.saveData) return;
    navigator.serviceWorker.ready.then(function (reg) {
      var w = navigator.serviceWorker.controller || reg.active;
      if (!w) return;
      w.postMessage({ type: 'warm', urls: urls });
      try { localStorage.setItem(PKEY, String(Date.now())); } catch (e) {}
    }).catch(function () {});
  }
  function later() { (window.requestIdleCallback || function (f) { setTimeout(f, 3000); })(function () { run(); runPoultry(); }); }
  if (document.readyState === 'complete') setTimeout(later, 2500); else window.addEventListener('load', function () { setTimeout(later, 2500); });
  window.addEventListener('online', function () { setTimeout(run, 2000); });
})();
