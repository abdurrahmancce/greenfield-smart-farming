"""Updates page, "What's new" pop-up and the changelog data."""
import re
from datetime import date

import changelog as C
from conftest import A, H

PW = "Gf-test-pw-91"


def _user(email="u@x.co"):
    c = A.app.test_client()
    c.post("/register", data={"name": "Una", "email": email, "password": PW, "confirm": PW}, headers=H)
    return c


def _set_seen(email, value):
    cn = A.get_db()
    cn.execute("UPDATE users SET seen_release=? WHERE email=?", (value, email))
    cn.commit()
    cn.close()


def _seen(email):
    cn = A.get_db()
    v = cn.execute("SELECT seen_release FROM users WHERE email=?", (email,)).fetchone()["seen_release"]
    cn.close()
    return v


# ── data ─────────────────────────────────────────────────────────────
def test_changelog_is_well_formed():
    assert len(C.RELEASES) >= 47
    assert len(set(C.VERSIONS)) == len(C.VERSIONS) and C.CURRENT == C.VERSIONS[-1] == f"u{len(C.RELEASES)}"
    dates = [date.fromisoformat(r["date"]) for r in C.RELEASES]
    assert dates == sorted(dates)
    for r in C.RELEASES:
        assert r["tag"] in C.TAGS and 0 < len(r["title"]) <= 90 and 0 < len(r["text"]) <= 420
        assert "<" not in r["title"] + r["text"]
    assert C.FUTURE and all(f["status"] and f["title"] and f["text"] for f in C.FUTURE)


def test_unseen_after():
    assert C.unseen_after(C.CURRENT) == []
    assert [r["version"] for r in C.unseen_after(C.VERSIONS[-3])] == [C.VERSIONS[-1], C.VERSIONS[-2]]
    assert len(C.unseen_after(None)) == 6 and len(C.unseen_after("nope")) == 6
    assert len(C.unseen_after("u1", limit=5)) == 5
    assert C.unseen_after(None)[0]["version"] == C.CURRENT           # newest first


# ── Updates page ─────────────────────────────────────────────────────
def test_updates_page_public_and_signed_in(client):
    anon = client.get("/updates")
    assert anon.status_code == 200 and b"upd-list" in anon.data and b"Sign in" in anon.data
    c = _user()
    r = c.get("/updates")
    assert r.status_code == 200
    html = r.data.decode()
    assert len(re.findall(r'<li class="upd-item" data-tag=', html)) == len(C.RELEASES)
    assert f"{len(C.RELEASES)} updates" in html and "Future updates" in html
    assert "Soil sensors on real ESP32 boards" in html
    assert 'id="whatsNew"' not in html                                # no pop-up on the full list


def test_opening_the_page_counts_as_seen_on_this_device(client):
    c = _user()
    _set_seen("u@x.co", "u40")
    assert b'id="whatsNew"' in c.get("/dashboard").data
    c.get("/updates")
    assert b'id="whatsNew"' not in c.get("/dashboard").data


# ── pop-up ───────────────────────────────────────────────────────────
def test_new_accounts_see_no_popup(client):
    c = _user()
    assert _seen("u@x.co") == C.CURRENT
    assert b'id="whatsNew"' not in c.get("/dashboard").data


def test_popup_lists_only_newer_entries_and_goes_away_once_seen(client):
    c = _user()
    _set_seen("u@x.co", "u45")
    html = c.get("/dashboard").data.decode()
    assert 'id="whatsNew"' in html and 'role="dialog"' in html and 'aria-modal="true"' in html
    assert "Latest update:" in html
    assert C.RELEASES[-1]["title"].replace("'", "&#39;") in html or C.RELEASES[-1]["title"] in html
    assert C.RELEASES[0]["title"] not in html                         # old entries are not repeated
    r = c.post("/api/updates/seen", headers=H)
    assert r.status_code == 200 and r.get_json()["current"] == C.CURRENT
    assert b'id="whatsNew"' not in c.get("/dashboard").data


def test_missing_marker_shows_latest_few(client):
    c = _user()
    _set_seen("u@x.co", None)
    html = c.get("/dashboard").data.decode()
    assert html.count("wn-card") >= 6


def test_demo_user_gets_no_popup(client):
    c = A.app.test_client()
    c.post("/demo", headers=H)
    r = c.get("/dashboard")
    if r.status_code == 200:
        assert b'id="whatsNew"' not in r.data


def test_seen_endpoint_needs_login_and_origin(client):
    assert client.post("/api/updates/seen", headers=H).status_code in (302, 401)
    c = _user()
    assert c.post("/api/updates/seen").status_code == 403             # no Origin header


def test_popup_markup_is_csp_safe(client):
    c = _user()
    _set_seen("u@x.co", "u40")
    html = c.get("/dashboard").data.decode()
    block = html[html.index('id="whatsNew"'):]
    block = block[:block.index("</div>\n</div>") + 20] if "</div>\n</div>" in block else block
    assert not re.search(r"\son[a-z]+\s*=", block) and "<script" not in block and "style=" not in block
