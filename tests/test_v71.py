"""v71: the What's-new pop-up and the green New tags are remembered per device, and the manifest icon links are versioned."""
import json
import re
from datetime import date, timedelta

import changelog as C
import newtags as nt
from conftest import A, H

PW = "Gf-test-pw-91"
FETCH = {**H, "X-GF-Fetch": "1"}
TODAY = date.today()


def _signup(email, name="Una"):
    c = A.app.test_client()
    c.post("/register", data={"name": name, "email": email, "password": PW, "confirm": PW}, headers=H)
    cn = A.get_db(); cn.execute("UPDATE users SET created_at='2000-01-01 00:00:00' WHERE email=?", (email,)); cn.commit(); cn.close()
    return c


def _login(email):
    """A second device: a fresh browser (own cookie jar) signed in to the same account."""
    c = A.app.test_client()
    c.get("/login")
    cn = A.get_db(); uid = cn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]; cn.close()
    with c.session_transaction() as s:
        s["user_id"] = uid
    return c


def _db_seen(email):
    cn = A.get_db(); v = cn.execute("SELECT seen_release FROM users WHERE email=?", (email,)).fetchone()["seen_release"]; cn.close()
    return v


def _set_db_seen(email, value):
    cn = A.get_db(); cn.execute("UPDATE users SET seen_release=? WHERE email=?", (value, email)); cn.commit(); cn.close()


def _popup(c):
    return b'id="whatsNew"' in c.get("/dashboard").data


# ── What's new pop-up ───────────────────────────────────────────────
def test_closing_the_popup_on_one_device_keeps_it_on_the_other(client):
    laptop = _signup("two@x.co")
    _set_db_seen("two@x.co", "u40")
    phone = _login("two@x.co")
    assert _popup(laptop) and _popup(phone)
    assert laptop.post("/api/updates/seen", headers=FETCH).get_json()["ok"] is True
    assert not _popup(laptop)                                         # gone on the device that closed it
    assert _popup(phone)                                              # still there on the other one
    phone.post("/api/updates/seen", headers=FETCH)
    assert not _popup(phone)


def test_the_account_marker_is_no_longer_changed(client):
    c = _signup("marker@x.co")
    _set_db_seen("marker@x.co", "u40")
    c.post("/api/updates/seen", headers=FETCH)
    c.get("/updates")
    assert _db_seen("marker@x.co") == "u40"                           # only the browser remembers


def test_opening_the_full_list_only_clears_this_device(client):
    laptop = _signup("list@x.co")
    _set_db_seen("list@x.co", "u40")
    phone = _login("list@x.co")
    laptop.get("/updates")
    assert not _popup(laptop) and _popup(phone)


def test_the_marks_of_two_people_in_one_browser_stay_apart(client):
    a = _signup("pa@x.co"); b_email = "pb@x.co"
    _signup(b_email)
    _set_db_seen("pa@x.co", "u40"); _set_db_seen(b_email, "u40")
    a.post("/api/updates/seen", headers=FETCH)
    with a.session_transaction() as s:                                # sign the other person in, in the same browser
        cn = A.get_db(); s["user_id"] = cn.execute("SELECT id FROM users WHERE email=?", (b_email,)).fetchone()["id"]; cn.close()
    assert _popup(a)


def test_a_forged_cookie_is_ignored(client):
    c = _signup("forged@x.co")
    _set_db_seen("forged@x.co", "u40")
    cn = A.get_db(); uid = cn.execute("SELECT id FROM users WHERE email='forged@x.co'").fetchone()["id"]; cn.close()
    for bad in ("<script>", "u99999", "", "u1" * 400):
        c.set_cookie(f"gf_wn_{uid}", bad)
        assert _popup(c)                                              # falls back to the account marker


def test_the_cookie_is_httponly_samesite_and_holds_only_a_release(client):
    c = _signup("ck@x.co")
    r = c.post("/api/updates/seen", headers=FETCH)
    sc = " ".join(r.headers.getlist("Set-Cookie"))
    assert "gf_wn_" in sc and "HttpOnly" in sc and "SameSite=Lax" in sc and C.CURRENT in sc
    assert "no-store" in r.headers["Cache-Control"]


# ── New pills ───────────────────────────────────────────────────────
def _rel(monkeypatch):
    e = [{"version": "u1", "date": (TODAY - timedelta(days=2)).isoformat(), "tag": "feature", "title": "t", "text": "x",
          "screens": ["poultry"], "sections": []}]
    monkeypatch.setattr(C, "RELEASES", e)


def _pills(c):
    return set(re.findall(r'data-new-nav="([a-z0-9-]+)"', c.get("/dashboard").get_data(as_text=True)))


def test_a_new_pill_cleared_on_one_device_stays_on_the_other(client, monkeypatch):
    _rel(monkeypatch)
    laptop = _signup("pill@x.co")
    phone = _login("pill@x.co")
    assert _pills(laptop) == {"poultry"} and _pills(phone) == {"poultry"}
    assert laptop.post("/api/new-seen", json={"screen": "poultry"}, headers=FETCH).get_json()["changed"] is True
    assert _pills(laptop) == set()
    assert _pills(phone) == {"poultry"}


def test_pill_marks_are_not_written_to_the_database(client, monkeypatch):
    _rel(monkeypatch)
    c = _signup("nodb@x.co")
    c.post("/api/new-seen", json={"screen": "poultry"}, headers=FETCH)
    cn = A.get_db(); n = cn.execute("SELECT COUNT(*) AS n FROM new_seen").fetchone()["n"]; cn.close()
    assert n == 0


def test_cookie_text_parser_is_strict():
    assert nt.parse_seen("poultry:57|plans:3") == {"poultry": 57, "plans": 3}
    assert nt.parse_seen("") == {} and nt.parse_seen(None) == {}
    assert nt.parse_seen("<b>:1|ok:2|UP:3|x:abc|y:-1|z:9999999") == {"ok": 2, "up": 3}
    big = "|".join(f"s{i}:1" for i in range(500))
    assert len(nt.parse_seen(big)) <= nt.MAX_SEEN
    assert nt.dump_seen({"b": 2, "a": 1}) == "a:1|b:2"


# ── installed-app icon ──────────────────────────────────────────────
def test_manifest_icon_links_carry_a_version():
    m = json.load(open("static/manifest.json", encoding="utf-8"))
    srcs = [i["src"] for i in m["icons"]] + [i["src"] for sc in m["shortcuts"] for i in sc["icons"]]
    assert srcs and all(re.search(r"\.png\?v=\d+$", s) for s in srcs), srcs
    assert m["id"] == "/dashboard"                                    # the app identity must NOT change, or it would install twice
    c = A.app.test_client()
    r = c.get(m["icons"][0]["src"])
    assert r.status_code == 200 and r.mimetype == "image/png"
