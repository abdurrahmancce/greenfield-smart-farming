"""v78: usage tracking - who uses which feature, per section, per e-mail, for 1/7/30 days (owner only)."""
import json
from datetime import timedelta

import pytest
from conftest import A, H
import usage as us
import realdata


def _user(email, name="N"):
    A._throttle_hits.clear()                 # many tests register from the same address
    c = A.app.test_client()
    c.post("/register", data={"name": name, "email": email, "password": "Gf-test-pw-91", "confirm": "Gf-test-pw-91"}, headers=H)
    return c


def _q(sql, *a):
    cn = A.get_db(); r = cn.execute(sql, a).fetchall(); cn.close(); return r


def _post(c, **d):
    return c.post("/api/usage", data=json.dumps(d), headers=dict(H, **{"Content-Type": "application/json", "X-GF-Fetch": "1"}))


def _uid(email):
    return _q("SELECT id FROM users WHERE email=?", email)[0]["id"]


def test_classify():
    assert us.classify("/irrigation") == "irrigation"
    assert us.classify("/dashboard") == "dashboard"
    assert us.classify("/section/cattle/dashboard") == "dashboard"
    assert us.classify("/section/crop/dashboard") is None
    assert us.classify("/livestock/5", "money") is not None
    assert us.classify("/livestock/5", "money") != us.classify("/livestock/5")
    assert us.classify("/admin") is None
    assert us.classify("/admin/usage") is None
    assert us.classify("//x") is None
    assert us.classify("/no/such/page") is None


def test_api_needs_login():
    r = A.app.test_client().post("/api/usage", data="{}", headers=dict(H, **{"Content-Type": "application/json"}))
    assert r.status_code in (302, 401)


def test_records_add_up_and_clamp():
    c = _user("use1@x.co")
    _post(c, path="/irrigation", section="crop", secs=0, view=1)
    _post(c, path="/irrigation", section="crop", secs=30)
    _post(c, path="/irrigation", section="crop", secs=9999)
    rows = _q("SELECT * FROM feature_usage WHERE user_id=?", _uid("use1@x.co"))
    assert len(rows) == 1
    assert rows[0]["feature"] == "irrigation" and rows[0]["section"] == "crop"
    assert rows[0]["views"] == 1
    assert rows[0]["seconds"] == 30 + 35


def test_unknown_things_are_ignored():
    c = _user("use2@x.co")
    _post(c, path="/irrigation", section="nope", secs=10, view=1)
    _post(c, path="/admin/usage", section="crop", secs=10, view=1)
    _post(c, path="/nothing", section="crop", secs=10, view=1)
    assert _post(c, path=123, section="crop", secs=10).status_code == 200
    assert _q("SELECT * FROM feature_usage WHERE user_id=?", _uid("use2@x.co")) == []


def test_rate_limit():
    c = _user("use3@x.co")
    codes = [_post(c, path="/irrigation", section="crop", secs=1).status_code for _ in range(14)]
    assert codes[:12] == [200] * 12 and 429 in codes[12:]


def test_admin_page_is_owner_only(monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    other = _user("plain@x.co")
    assert other.get("/admin/usage").status_code == 404
    assert A.app.test_client().get("/admin/usage").status_code in (302, 401)
    boss = _user("boss@x.co", "Boss")
    assert boss.get("/admin/usage").status_code == 200


def test_admin_sees_sections_emails_and_ranges(monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss2@x.co"})
    boss = _user("boss2@x.co", "Boss")
    c = _user("farmer-a@x.co", "Farmer A")
    _post(c, path="/irrigation", section="crop", secs=20, view=1)
    _post(c, path="/livestock/1", section="cattle", secs=15, view=1)
    uid = _uid("farmer-a@x.co")
    old = (realdata.bd_today() - timedelta(days=10)).isoformat()
    cn = A.get_db()
    cn.execute("INSERT INTO feature_usage (user_id, day, section, feature, seconds, views) VALUES (?,?,?,?,?,?)",
               (uid, old, "goat", "dashboard", 600, 3))
    cn.commit(); cn.close()
    t1 = boss.get("/admin/usage?days=1").get_data(as_text=True)
    assert "farmer-a@x.co" in t1
    t7 = boss.get("/admin/usage?days=7").get_data(as_text=True)
    t30 = boss.get("/admin/usage?days=30").get_data(as_text=True)
    assert "farmer-a@x.co" in t7 and "farmer-a@x.co" in t30
    assert "goat" in t30.lower() or "Goat" in t30
    assert t30 != t7
    q = boss.get("/admin/usage?days=30&q=zzz-nobody").get_data(as_text=True)
    assert "farmer-a@x.co" not in q
    q2 = boss.get("/admin/usage?days=30&q=farmer-a").get_data(as_text=True)
    assert "farmer-a@x.co" in q2


def test_demo_users_are_not_counted(monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss3@x.co"})
    boss = _user("boss3@x.co", "Boss")
    uid = _uid("boss3@x.co")
    cn = A.get_db()
    cn.execute("INSERT INTO users (name, email, password, role) VALUES (?,?,?,?)", ("Dem", "demo-zzz@x.co", "x", "demo"))
    cn.commit()
    did = cn.execute("SELECT id FROM users WHERE email=?", ("demo-zzz@x.co",)).fetchone()["id"]
    cn.execute("INSERT INTO feature_usage (user_id, day, section, feature, seconds, views) VALUES (?,?,?,?,?,?)",
               (did, realdata.bd_today().isoformat(), "crop", "irrigation", 500, 5))
    cn.commit(); cn.close()
    assert "demo-zzz@x.co" not in boss.get("/admin/usage?days=30").get_data(as_text=True)


def test_page_has_section_attribute_and_script_only_when_signed_in():
    c = _user("use4@x.co")
    html = c.get("/dashboard").get_data(as_text=True)
    assert "data-gf-section" in html and "usage.js" in html
    out = A.app.test_client().get("/login").get_data(as_text=True)
    assert "usage.js" not in out


def test_data_is_deleted_and_exported():
    c = _user("use5@x.co")
    _post(c, path="/irrigation", section="crop", secs=5, view=1)
    uid = _uid("use5@x.co")
    exp = c.get("/profile/export")
    if exp.status_code == 200:
        assert "feature_usage" in exp.get_data(as_text=True)
    cn = A.get_db(); A.delete_user_data(cn, uid); cn.commit(); cn.close()
    assert _q("SELECT * FROM feature_usage WHERE user_id=?", uid) == []


def test_privacy_page_mentions_it():
    t = A.app.test_client().get("/privacy").get_data(as_text=True)
    assert "180" in t
