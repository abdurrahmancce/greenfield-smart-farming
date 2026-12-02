/* Robot check helper: never send a form before Cloudflare's check has produced its token. */
(function () {
  "use strict";
  function note(form, text) {
    var n = form.querySelector(".gf-ts-note");
    if (!n) {
      n = document.createElement("p");
      n.className = "gf-ts-note";
      n.setAttribute("role", "status");
      n.style.cssText = "font-size:12.5px;color:#777;margin:8px 0 0;text-align:center";
      var btn = form.querySelector("button[type=submit]");
      (btn && btn.parentNode ? btn.parentNode : form).appendChild(n);
    }
    n.textContent = text;
  }
  function release(form) {
    var b = form.querySelector("button[type=submit]");
    if (b && b.dataset.gfLabel) { b.innerHTML = b.dataset.gfLabel; b.disabled = false; delete b.dataset.gfLabel; }
    form.dataset.gfWait = "";
  }
  // Turnstile calls this (data-callback) as soon as the token is ready.
  window.gfTsDone = function () {
    document.querySelectorAll("form").forEach(function (f) {
      if (f.dataset.gfWait === "1") {
        f.dataset.gfWait = "";
        note(f, "");
        if (f.requestSubmit) f.requestSubmit(); else f.submit();
      }
    });
  };
  document.addEventListener("submit", function (e) {
    var f = e.target;
    if (!f || !f.querySelector || !f.querySelector(".cf-turnstile")) return;
    var t = f.querySelector('input[name="cf-turnstile-response"]');
    if (t && t.value) return;                       // check done: send normally
    e.preventDefault();
    e.stopImmediatePropagation();
    f.dataset.gfWait = "1";
    var b = f.querySelector("button[type=submit]");
    if (b && !b.dataset.gfLabel) { b.dataset.gfLabel = b.innerHTML; b.disabled = true; b.textContent = "Checking you are human\u2026"; }
    setTimeout(function () {
      if (f.dataset.gfWait === "1") {
        release(f);
        note(f, "The security check could not load. Check your connection, turn off ad-blockers for this site, then reload the page.");
      }
    }, 15000);
  }, true);
})();
