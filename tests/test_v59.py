"""v59: Free / Pro plans - daily AI-photo allowance, open-batch limit, request + admin switch, nothing deleted."""
import datetime as dt
import io
import json
from conftest import A, H
import plans
import realdata
import vision


def _user(email, name="N"):
    c = A.app.test_client()
    c.post("/register", data={"name": name, "email": email, "password": "Gf-test-pw-91", "confirm": "Gf-test-pw-91"}, headers=H)
    return c


def _q(sql, *a):
    cn = A.get_db(); r = cn.execute(sql, a).fetchall(); cn.close(); return r


def _x(sql, *a):
    cn = A.get_db(); cn.execute(sql, a); cn.commit(); cn.close()


def _fake_vision(monkeypatch, fail=False):
    monkeypatch.setattr(vision, "provider", lambda: "test")
    def analyze(data, crop, notes, lang):
        if fail:
            raise vision.VisionError("blurry")
        return {"primary_diagnosis": "Leaf spot", "confidence": 60, "severity": "low", "health_status": "diseased"}
    monkeypatch.setattr(vision, "analyze", analyze)


def _scan(c):
    return c.post("/api/disease-image", data={"image": (io.BytesIO(b"\xff\xd8\xff" + b"0" * 200), "a.jpg"), "crop_type": "Rice"},
                  headers=H, content_type="multipart/form-data")


def test_plan_rules():
    today = "2026-12-18"
    assert not plans.pro_active("free", "", today) and not plans.pro_active("", "", today)
    assert plans.pro_active("pro", "", today) and plans.pro_active("pro", "2026-12-18", today)
    assert not plans.pro_active("pro", "2026-12-17", today)
    assert plans.limits_for(True)["scans_per_day"] > plans.limits_for(False)["scans_per_day"]
    assert plans.extend_until("", today, 30) == "2027-01-17"
    assert plans.extend_until("2027-03-01", today, 30) == "2027-03-31"           # counted from the later date
    assert plans.extend_until("2026-01-01", today, 30) == "2027-01-17"           # an old end date is not a head start


def test_free_user_daily_photo_limit_and_pro_raises_it(client, monkeypatch):
    monkeypatch.setitem(plans.FREE, "scans_per_day", 2)
    _fake_vision(monkeypatch)
    c = _user("f1@x.co")
    assert _scan(c).status_code == 200 and _scan(c).status_code == 200
    r = _scan(c)
    assert r.status_code == 429 and r.get_json()["limit_reached"] is True and "Free" in r.get_json()["error"]
    assert b"2 / 2" in c.get("/disease").data
    uid = _q("SELECT id FROM users WHERE email='f1@x.co'")[0]["id"]
    _x("UPDATE users SET plan='pro', plan_until='' WHERE id=?", uid)
    assert _scan(c).status_code == 200                                              # Pro: the Free limit no longer applies
    _x("UPDATE users SET plan_until=? WHERE id=?", (realdata.bd_today() - dt.timedelta(days=1)).isoformat(), uid)
    assert _scan(c).status_code == 429                                              # Pro ended yesterday: back to Free


def test_failed_analysis_does_not_use_the_allowance(client, monkeypatch):
    monkeypatch.setitem(plans.FREE, "scans_per_day", 1)
    _fake_vision(monkeypatch, fail=True)
    c = _user("f2@x.co")
    assert _scan(c).status_code == 422 and _scan(c).status_code == 422
    assert _q("SELECT n FROM quota_daily") == []
    _fake_vision(monkeypatch)
    assert _scan(c).status_code == 200 and _scan(c).status_code == 429


def test_limits_are_per_person_and_per_day(client, monkeypatch):
    monkeypatch.setitem(plans.FREE, "scans_per_day", 1)
    _fake_vision(monkeypatch)
    a, b = _user("f3@x.co"), _user("f4@x.co")
    assert _scan(a).status_code == 200 and _scan(a).status_code == 429
    assert _scan(b).status_code == 200                                              # somebody else's use does not count
    _x("UPDATE quota_daily SET day='2000-01-01'")                                   # yesterday's use is not today's
    assert _scan(a).status_code == 200


def test_poultry_open_batch_limit_only_stops_new_batches(client, monkeypatch):
    monkeypatch.setitem(plans.FREE, "poultry_batches", 2)
    c = _user("f5@x.co")
    d = (realdata.bd_today() - dt.timedelta(days=3)).isoformat()
    add = lambda n: c.post("/poultry/add", data={"name": n, "kind": "broiler", "start_date": d, "count": "10", "chick_price": "5"}, headers=H)
    add("a"); add("b"); add("c")
    assert len(_q("SELECT id FROM poultry_batches")) == 2                           # the third open batch was refused
    first = _q("SELECT id FROM poultry_batches ORDER BY id")[0]["id"]
    c.post(f"/poultry/{first}/close", data={}, headers=H)
    add("d")
    assert len(_q("SELECT id FROM poultry_batches")) == 3                           # a closed batch frees a place; nothing was deleted


def test_request_pro_once_and_admin_switches_it_on_and_off(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss, farmer = _user("boss@x.co", "Boss"), _user("farmer@x.co", "Rahim")
    assert b"Free" in farmer.get("/plans").data
    farmer.post("/plans/request", data={"note": "4 sheds"}, headers=H)
    farmer.post("/plans/request", data={"note": "again"}, headers=H)
    assert len(_q("SELECT id FROM plan_requests")) == 1 and _q("SELECT note FROM plan_requests")[0]["note"] == "4 sheds"
    page = boss.get("/admin").data
    assert b"Rahim" in page and b"farmer@x.co" in page and b"4 sheds" in page
    # only the admin can use the buttons: for everybody else the address does not exist
    assert farmer.post("/admin/plan/grant", data={"email": "farmer@x.co", "days": "30"}, headers=H).status_code == 404
    assert _q("SELECT plan FROM users WHERE email='farmer@x.co'")[0]["plan"] != "pro"
    assert boss.post("/admin/plan/grant", data={"email": "farmer@x.co", "days": "0"}, headers=H).status_code == 302
    assert _q("SELECT plan FROM users WHERE email='farmer@x.co'")[0]["plan"] != "pro"           # 0 days is not accepted
    boss.post("/admin/plan/grant", data={"email": "farmer@x.co", "days": "30"}, headers=H)
    row = _q("SELECT plan, plan_until FROM users WHERE email='farmer@x.co'")[0]
    assert row["plan"] == "pro" and row["plan_until"] == (realdata.bd_today() + dt.timedelta(days=30)).isoformat()
    assert _q("SELECT status FROM plan_requests")[0]["status"] == "done"
    pg = farmer.get("/plans").data
    assert b"Runs until" in pg and b"/plans/request" not in pg                   # Pro shows its end date; no request form any more
    boss.post("/admin/plan/grant", data={"email": "farmer@x.co", "days": "30"}, headers=H)          # a second grant adds on
    assert _q("SELECT plan_until FROM users WHERE email='farmer@x.co'")[0]["plan_until"] == (realdata.bd_today() + dt.timedelta(days=60)).isoformat()
    boss.post("/admin/plan/revoke", data={"email": "farmer@x.co"}, headers=H)
    row = _q("SELECT plan, plan_until FROM users WHERE email='farmer@x.co'")[0]
    assert row["plan"] == "free" and row["plan_until"] == ""


def test_demo_cannot_request_and_owner_is_not_limited(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss2@x.co"})
    monkeypatch.setitem(plans.FREE, "scans_per_day", 1)
    _fake_vision(monkeypatch)
    boss = _user("boss2@x.co")
    assert _scan(boss).status_code == 200 and _scan(boss).status_code == 200      # the owner gets the Pro allowance
    d = A.app.test_client(); d.post("/demo", headers=H)
    assert _q("SELECT id FROM users WHERE role='demo'")                              # the demo account really exists
    assert d.get("/plans").status_code == 200
    d.post("/plans/request", data={"note": "x"}, headers=H)
    assert _q("SELECT id FROM plan_requests") == []


def test_plan_data_follows_the_person(client):
    c = _user("f6@x.co")
    c.post("/plans/request", data={"note": "n"}, headers=H)
    _x("INSERT INTO quota_daily (user_id,day,kind,n) VALUES ((SELECT id FROM users WHERE email='f6@x.co'),'2026-12-18','scan',3)")
    exp = json.loads(c.get("/account/export").data)
    assert exp["plan_requests"] and exp["plan_requests"][0]["note"] == "n"
    cn = A.get_db(); uid = cn.execute("SELECT id FROM users WHERE email='f6@x.co'").fetchone()["id"]
    A.delete_user_data(cn, uid); cn.commit(); cn.close()
    assert _q("SELECT id FROM plan_requests") == [] and _q("SELECT id FROM quota_daily") == []


def test_plans_page_is_private_and_linked(client):
    assert A.app.test_client().get("/plans").status_code in (302, 401)
    c = _user("f7@x.co")
    html = c.get("/dashboard").data.decode()
    assert 'href="/plans"' in html
    assert "nothing is deleted" in c.get("/plans").data.decode().lower()
