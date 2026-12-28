"""v63: the green "New" pills - rules, the seen-call, per-person memory, and that nothing leaks or breaks."""
import json
import os
import re
from datetime import date, timedelta

import pytest

import changelog as C
import newtags as nt
from conftest import A, H

PW = "Gf-test-pw-91"
TODAY = date.today()
FETCH = {**H, "X-GF-Fetch": "1"}


def _e(days_ago, screens=(), sections=()):
    return {"date": (TODAY - timedelta(days=days_ago)).isoformat(), "tag": "feature", "title": "t", "text": "x",
            "screens": list(screens), "sections": list(sections)}


@pytest.fixture
def rel(client, monkeypatch):
    """Three updates: an old one (stale), one on Plans (with a section), one on Poultry."""
    entries = [_e(40, ["market"]), _e(3, ["plans"], ["plans:statement"]), _e(2, ["poultry"])]
    entries = [dict(version=f"u{i}", **e) for i, e in enumerate(entries, 1)]
    monkeypatch.setattr(C, "RELEASES", entries)
    return entries


def _user(email, name="N", old=True):
    c = A.app.test_client()
    c.post("/register", data={"name": name, "email": email, "password": PW, "confirm": PW}, headers=H)
    if old:                                     # an account that already existed before the updates
        cn = A.get_db(); cn.execute("UPDATE users SET created_at='2000-01-01 00:00:00' WHERE email=?", (email,)); cn.commit(); cn.close()
    return c


def _q(sql, *a):
    cn = A.get_db(); r = cn.execute(sql, a).fetchall(); cn.close(); return r


def _seen(c, screen):
    return c.post("/api/new-seen", json={"screen": screen}, headers=FETCH)


def _navpills(html):
    return set(re.findall(r'data-new-nav="([a-z0-9-]+)"', html))


# ── the rules ─────────────────────────────────────────────────────────────────────────────
def test_screen_of():
    assert nt.screen_of("/poultry/5?tab=daily") == "poultry"
    assert nt.screen_of("poultry") == "poultry" and nt.screen_of("/") == "" and nt.screen_of(None) == ""
    assert nt.section_screen("plans:statement") == "plans"


def test_pending_rules(rel):
    s, sec = nt.pending(rel, {}, TODAY, "2000-01-01")
    assert s == {"plans", "poultry"} and sec == {"plans:statement"}            # the 40-day-old one is stale
    s, sec = nt.pending(rel, {"plans": 2}, TODAY, "2000-01-01")
    assert s == {"poultry"} and sec == set()                                    # opened Plans -> its pills are gone
    s, _ = nt.pending(rel, {"plans": 1, "poultry": 3}, TODAY, "2000-01-01")
    assert s == {"plans"}                                                       # seen an earlier update only: still new
    assert nt.pending(rel, {}, TODAY, (TODAY + timedelta(days=1)).isoformat()) == (set(), set())   # joined after: not new
    assert nt.pending(rel, {}, TODAY, "") [0] == {"plans", "poultry"}           # unknown sign-up day: no cut-off


def test_freshness_window_edges():
    inside, outside, future = _e(nt.FRESH_DAYS, ["a"]), _e(nt.FRESH_DAYS + 1, ["b"]), _e(-1, ["c"])
    assert nt.pending([inside, outside, future], {}, TODAY, "")[0] == {"a"}


def test_changelog_tags_are_well_formed():
    assert nt.known_screens(C.RELEASES)
    for r in C.RELEASES:
        assert isinstance(r["screens"], list) and isinstance(r["sections"], list)
        for s in r["screens"]:
            assert re.fullmatch(r"[a-z][a-z0-9-]{0,30}", s), s
        for k in r["sections"]:
            assert re.fullmatch(r"[a-z][a-z0-9-]{0,30}:[a-z0-9-]{1,30}", k), k
            assert nt.section_screen(k) in r["screens"], f"{k}: its screen must be listed in screens too"


def test_every_section_pill_in_a_template_is_tagged_by_some_update():
    used = set()
    for root, _, files in os.walk("templates"):
        for f in files:
            used |= set(re.findall(r"new_pill\('([a-z0-9-]+:[a-z0-9-]+)'\)", open(os.path.join(root, f), encoding="utf-8").read()))
    tagged = {k for r in C.RELEASES for k in r["sections"]}
    assert used, "no section pills found"
    assert used <= tagged, used - tagged


def test_all_menu_screens_exist():
    """Each screen an update is tagged with must be a real page, or its pill could never be cleared."""
    paths = {nt.screen_of(str(r.rule)) for r in A.app.url_map.iter_rules() if "GET" in r.methods}
    for s in nt.known_screens(C.RELEASES):
        assert s in paths, s


# ── what people see ───────────────────────────────────────────────────────────────────────
def test_menu_pill_shows_then_clears_for_good(rel):
    c = _user("a@x.co")
    h = c.get("/dashboard").get_data(as_text=True)
    assert _navpills(h) == {"plans", "poultry"} and "data-new-screen" not in h
    h = c.get("/poultry").get_data(as_text=True)
    assert _navpills(h) == {"plans"}                                  # not shown for the screen you are on
    assert 'data-new-screen="poultry"' in h                           # ...but the page will report it was opened
    r = _seen(c, "poultry")
    assert r.get_json() == {"ok": True, "changed": True}
    assert "no-store" in r.headers.get("Cache-Control", "")
    assert _navpills(c.get("/dashboard").get_data(as_text=True)) == {"plans"}   # reload: Poultry's pill is gone for good
    assert "data-new-screen" not in c.get("/poultry").get_data(as_text=True)
    assert _q("SELECT 1 FROM new_seen") == []                         # remembered in this browser, not in the database


def test_section_pill_stays_for_the_visit_then_goes(rel):
    c = _user("a@x.co")
    h = c.get("/plans").get_data(as_text=True)
    assert h.count('<span class="new-pill new-pill-sm">') == 1        # Financial statement row (the sound toggle is not tagged here)
    assert 'data-new-screen="plans"' in h
    _seen(c, "plans")
    h = c.get("/plans").get_data(as_text=True)
    assert "new-pill-sm" not in h and "data-new-screen" not in h and "plans" not in _navpills(h)


def test_each_person_has_their_own_memory(rel):
    a, b = _user("a@x.co"), _user("b@x.co")
    _seen(a, "poultry"); _seen(a, "plans")
    assert _navpills(a.get("/dashboard").get_data(as_text=True)) == set()
    assert _navpills(b.get("/dashboard").get_data(as_text=True)) == {"plans", "poultry"}


def test_a_new_account_gets_no_pills_for_things_that_existed_before(rel):
    c = _user("fresh@x.co", old=False)
    assert _navpills(c.get("/dashboard").get_data(as_text=True)) == set()


def test_logged_out_pages_have_no_pills(rel):
    c = A.app.test_client()
    for url in ("/", "/login", "/updates"):
        h = c.get(url).get_data(as_text=True)
        assert '<span class="new-pill' not in h and "data-new-screen" not in h


def test_bangla_label(rel):
    c = _user("a@x.co")
    c.get("/set-language/bn")
    h = c.get("/dashboard").get_data(as_text=True)
    assert re.search(r'data-new-nav="plans">নতুন</span>', h) and ">New</span>" not in h


def test_a_failure_never_breaks_a_page(rel, monkeypatch):
    c = _user("a@x.co")
    monkeypatch.setattr(C, "RELEASES", None)                          # something goes badly wrong inside the pill code
    r = c.get("/dashboard")
    assert r.status_code == 200 and '<span class="new-pill' not in r.get_data(as_text=True)


# ── the seen-call ─────────────────────────────────────────────────────────────────────────
def test_seen_needs_sign_in(rel):
    anon = A.app.test_client()
    assert anon.post("/api/new-seen", json={"screen": "plans"}, headers=FETCH).status_code == 401
    assert anon.post("/api/new-seen", json={"screen": "plans"}, headers=H).status_code == 302
    assert not [k for k in ("gf_new_1", "gf_new_2") if anon.get_cookie(k)]


def test_seen_ignores_anything_no_update_mentions(rel):
    c = _user("a@x.co")
    for body in ({"screen": "nope"}, {"screen": ""}, {"screen": "x" * 500}, {"screen": ["plans"]}, {"screen": None}, [], "plans", 7):
        r = c.post("/api/new-seen", data=json.dumps(body), content_type="application/json", headers=FETCH)
        assert r.status_code == 200 and r.get_json()["changed"] is False
    assert c.post("/api/new-seen", data="not json", content_type="text/plain", headers=FETCH).get_json()["changed"] is False
    uid = _q("SELECT id FROM users WHERE email='a@x.co'")[0]["id"]
    assert c.get_cookie(f"gf_new_{uid}") is None                     # nothing remembered for rubbish input


def test_seen_is_idempotent_and_screen_name_is_normalised(rel):
    c = _user("a@x.co")
    for s in ("plans", "/plans", "Plans", "/plans/extra?x=1"):
        assert _seen(c, s).get_json()["changed"] is True
    ck = [c.get_cookie(f"gf_new_{i}") for i in range(1, 50)]
    assert [x.value for x in ck if x] == ["plans:3"]


def test_seen_is_rate_limited(rel):
    A._throttle_hits.clear()
    c = _user("a@x.co")
    codes = [c.post("/api/new-seen", json={"screen": "nope"}, headers=FETCH).status_code for _ in range(92)]
    assert codes.count(200) == 90 and codes[-1] == 429


# ── privacy ───────────────────────────────────────────────────────────────────────────────
def test_export_and_delete_cover_the_old_table(rel):
    """Rows written before v71 (per account) are still exported and deleted; new marks live in the browser."""
    c = _user("a@x.co")
    uid = _q("SELECT id FROM users WHERE email='a@x.co'")[0]["id"]
    cn = A.get_db(); cn.execute("INSERT INTO new_seen (user_id, screen, seen_n) VALUES (?,?,?)", (uid, "poultry", 3)); cn.commit(); cn.close()
    data = json.loads(c.get("/account/export").get_data(as_text=True))
    assert data["new_tags_seen"] == [{"screen": "poultry", "seen_n": 3}]
    cn = A.get_db(); A.delete_user_data(cn, uid); cn.commit(); cn.close()
    assert _q("SELECT 1 FROM new_seen WHERE user_id=?", uid) == []


# ── files ─────────────────────────────────────────────────────────────────────────────────
def test_js_and_service_worker():
    js = open("static/js/newtags.js", encoding="utf-8").read()
    assert "/api/new-seen" in js and "innerHTML" not in js and "eval(" not in js
    assert "/static/js/newtags.js" in open("static/sw.js", encoding="utf-8").read()
    assert "js/newtags.js" in open("templates/base.html", encoding="utf-8").read()


def test_whats_new_popup_is_unchanged(rel):
    """The pop-up and its 'seen' marker work exactly as before."""
    c = _user("a@x.co")
    assert c.post("/api/updates/seen", headers=FETCH).get_json()["ok"] is True
