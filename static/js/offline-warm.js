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
               '/forecast', '/planner', '/weather', '/analytics', '/disease', '/fertilizer', '/poultry', '/updates'];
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
  function later() { (window.requestIdleCallback || function (f) { setTimeout(f, 3000); })(run); }
  if (document.readyState === 'complete') setTimeout(later, 2500); else window.addEventListener('load', function () { setTimeout(later, 2500); });
  window.addEventListener('online', function () { setTimeout(run, 2000); });
})();
