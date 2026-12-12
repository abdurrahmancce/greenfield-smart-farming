"""v50: online/offline pill, static caching + gzip + versioned URLs, connection pool, avatar fallback, dark fixes."""
import os, gzip, time
from conftest import A, H

ROOT = os.path.dirname(os.path.dirname(__file__))
def _read(p): return open(os.path.join(ROOT, p), encoding="utf-8").read()


def _login(client, email="v50@x.co"):
    c = A.app.test_client()
    c.post("/register", data={"name": "V Fifty", "email": email, "password": "Gf-test-pw-91", "confirm": "Gf-test-pw-91"}, headers=H)
    return c


def test_net_pill_markup_script_and_precache(client):
    c = _login(client)
    html = c.get("/dashboard", follow_redirects=True).get_data(as_text=True)
    assert 'id="netPill"' in html and "net-status.js" in html and 'class="net-banner"' in html
    js = _read("static/js/net-status.js")
    assert "/healthz" in js and "navigator.onLine" in js and "gf:net" in js
    assert "/static/js/net-status.js" in _read("static/sw.js")
    assert "addEventListener('offline', () => show(" not in _read("templates/base.html")      # old duplicate toast gone


def test_static_urls_are_versioned_and_cached_for_a_year(client):
    html = client.get("/login").get_data(as_text=True)
    assert "style.css?v=" in html
    r = client.get("/static/css/style.css?v=123")
    assert r.status_code == 200 and "immutable" in r.headers["Cache-Control"] and "max-age=31536000" in r.headers["Cache-Control"]
    r2 = client.get("/static/css/style.css")
    assert "must-revalidate" in r2.headers["Cache-Control"]


def test_static_text_is_gzipped_and_round_trips(client):
    plain = client.get("/static/css/style.css").get_data()
    r = client.get("/static/css/style.css?v=1", headers={"Accept-Encoding": "gzip"})
    assert r.headers.get("Content-Encoding") == "gzip" and "Accept-Encoding" in r.headers.get("Vary", "")
    assert gzip.decompress(r.get_data()) == plain and len(r.get_data()) < len(plain) * 0.5
    r = client.get("/static/css/style.css?v=1")                                           # no gzip requested
    assert "Content-Encoding" not in r.headers and r.get_data() == plain


def test_private_pages_are_never_compressed_or_cached(client):
    c = _login(client, "v50b@x.co")
    r = c.get("/dashboard", headers={"Accept-Encoding": "gzip"}, follow_redirects=True)
    assert "Content-Encoding" not in r.headers and "no-store" in r.headers.get("Cache-Control", "")


def test_pool_reuses_checks_and_falls_back():
    import dbpool

    class Conn:
        closed = 0
        def __init__(s): s.rolled = 0; s.fail = False
        def rollback(s): s.rolled += 1
        def close(s): s.closed = 1
        def cursor(s):
            conn = s
            class Cur:
                def execute(self, q):
                    if conn.fail: raise RuntimeError("server closed the connection")
                def close(self): pass
            return Cur()
    made = []
    def connect(dsn):
        c = Conn(); made.append(c); return c
    pool = dbpool.PgPool("dsn", connect, maxidle=2, max_age=100, check_after=0.01)
    a = pool.get(); pool.put(a)
    assert pool.get() is a and len(made) == 1                    # reused, not reopened
    pool.put(a); a.fail = True; time.sleep(0.02)
    b = pool.get()                                               # failed health check -> discarded, new connection
    assert b is not a and a.closed == 1 and len(made) == 2
    c1, c2, c3 = pool.get(), pool.get(), pool.get()
    for x in (c1, c2, c3): pool.put(x)
    assert pool.idle_count() == 2 and sum(x.closed for x in (c1, c2, c3)) == 1   # cap respected, extra closed
    d = Conn(); d.closed = 1; pool.put(d)                        # an already-closed connection is never kept
    assert pool.idle_count() == 2


def test_pg_wrapper_close_is_idempotent_and_returns_once():
    class P:
        def __init__(s): s.back = []
        def put(s, c): s.back.append(c)
    class Raw:
        def __init__(s): s.rb = 0
        def rollback(s): s.rb += 1
    pool, raw = P(), Raw()
    w = A.PGConnWrapper(raw, pool)
    w.close(); w.close()
    assert pool.back == [raw]                                    # returned exactly once
    w.rollback()                                                 # after close: must not touch the shared connection
    assert raw.rb == 0


def test_avatar_fallback_and_dark_css_present():
    assert "'.gf-avatar, .ud-photo'" in _read("static/js/ui.js")
    css = _read("static/css/style.css")
    for sel in ('[data-theme="dark"] .user-btn:hover', '[data-theme="dark"] .home-nav', '[data-theme="dark"] .pnl-income',
                '[data-theme="dark"] .badge-blue', ".net-pill[data-state=\"offline\"]"):
        assert sel in css, sel
    assert "tk-note" in css and "skel-row" in css


def test_changelog_has_u50_and_still_valid():
    import changelog as C
    assert C.RELEASES[-1]["tag"] == "ui" and "Online indicator" in C.RELEASES[-1]["title"]
