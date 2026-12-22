"""v60: alerts - a badge (and chime) for the owner when somebody asks for Pro, and for the person when Pro is switched on."""
import json
import re
from conftest import A, H


def _user(email, name="N"):
    c = A.app.test_client()
    c.post("/register", data={"name": name, "email": email, "password": "Gf-test-pw-91", "confirm": "Gf-test-pw-91"}, headers=H)
    return c


def _q(sql, *a):
    cn = A.get_db(); r = cn.execute(sql, a).fetchall(); cn.close(); return r


def _n(c):
    r = c.get("/api/notify")
    assert r.status_code == 200
    return r.get_json()


def test_notify_needs_login_and_is_never_cached(client):
    assert A.app.test_client().get("/api/notify").status_code in (302, 401)
    c = _user("n1@x.co")
    r = c.get("/api/notify")
    j = r.get_json(); assert j["admin"] is None and j["unread"] == 0 and j["sig"].startswith("u:")
    assert "no-store" in r.headers.get("Cache-Control", "")


def test_owner_sees_open_requests_others_do_not(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss, farmer, other = _user("boss@x.co", "Boss"), _user("farmer@x.co", "Rahim"), _user("other@x.co")
    assert _n(boss)["admin"] == 0
    farmer.post("/plans/request", data={"note": "sheds"}, headers=H)
    assert _n(boss)["admin"] == 1
    assert _n(farmer)["admin"] is None and _n(other)["admin"] is None            # nobody else learns anything about requests
    body = json.dumps(boss.get("/api/notify").get_json())
    assert "Rahim" not in body and "farmer@x.co" not in body and "sheds" not in body      # counts only
    boss.post("/admin/plan/request/%d/dismiss" % _q("SELECT id FROM plan_requests")[0]["id"], data={}, headers=H)
    assert _n(boss)["admin"] == 0


def test_person_gets_one_notice_when_pro_is_switched_on(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss, farmer, other = _user("boss@x.co"), _user("farmer@x.co"), _user("other@x.co")
    farmer.post("/plans/request", data={}, headers=H)
    assert _n(boss)["admin"] == 1 and _n(farmer)["unread"] == 0
    boss.post("/admin/plan/grant", data={"email": "farmer@x.co", "days": "30"}, headers=H)
    assert _n(farmer)["unread"] == 1 and _n(other)["unread"] == 0 and _n(boss)["admin"] == 0
    page = farmer.get("/plans").data.decode()
    assert "Your Pro plan was switched on" in page and "runs until" in page
    assert _n(farmer)["unread"] == 0                                              # seeing the page clears it
    assert "Your Pro plan was switched on" not in farmer.get("/plans").data.decode()
    boss.post("/admin/plan/grant", data={"email": "farmer@x.co", "days": "30"}, headers=H)       # a renewal is a new notice
    assert _n(farmer)["unread"] == 1


def test_notify_and_admin_buttons_are_rate_limited(client, monkeypatch):
    monkeypatch.setattr(A, "_throttle_hits", {})
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss, c = _user("boss@x.co"), _user("n2@x.co")
    codes = [c.get("/api/notify").status_code for _ in range(245)]
    assert codes[:240] == [200] * 240 and 429 in codes[240:]
    r = c.get("/api/notify")
    assert r.status_code == 429 and r.headers.get("Retry-After")
    assert _n(boss)["admin"] == 0                                                  # one person's limit never blocks another
    codes = [boss.post("/admin/plan/revoke", data={"email": "n2@x.co"}, headers=H).status_code for _ in range(63)]
    assert codes[:60] == [302] * 60 and 429 in codes[60:]


def test_admin_page_shows_waiting_days_and_recent_changes(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss, farmer = _user("boss@x.co"), _user("farmer@x.co", "Rahim")
    farmer.post("/plans/request", data={"note": "n"}, headers=H)
    html = boss.get("/admin").data.decode()
    assert "Waiting" in html and "0 days" in html and 'data-confirm="Switch Pro on for Rahim for 30 days?"' in html
    boss.post("/admin/plan/grant", data={"email": "farmer@x.co", "days": "30"}, headers=H)
    boss.post("/admin/plan/revoke", data={"email": "farmer@x.co"}, headers=H)
    html = boss.get("/admin").data.decode()
    assert "plan changes" in html and "Switched on" in html and "Switched off" in html and "farmer@x.co" in html
    assert 'data-confirm="Switch Pro off for' not in html                          # nobody is on Pro now, so no such button


def test_badges_are_wired_for_the_owner_only(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss, farmer = _user("boss@x.co"), _user("farmer@x.co")
    hb, hf = boss.get("/dashboard").data.decode(), farmer.get("/dashboard").data.decode()
    assert 'data-notify="admin"' in hb and 'data-notify="admin"' not in hf
    assert 'data-notify="plans"' in hb and 'data-notify="plans"' in hf and "js/notify.js" in hf
    assert 'id="gfSoundToggle"' in farmer.get("/plans").data.decode() and 'id="gfSoundToggle"' in boss.get("/admin").data.decode()


def test_alerts_are_removed_with_the_account(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss, farmer = _user("boss@x.co"), _user("farmer@x.co")
    boss.post("/admin/plan/grant", data={"email": "farmer@x.co", "days": "30"}, headers=H)
    exp = json.loads(farmer.get("/account/export").data)
    assert exp["notifications"] and exp["notifications"][0]["kind"] == "pro_on"
    cn = A.get_db(); uid = cn.execute("SELECT id FROM users WHERE email='farmer@x.co'").fetchone()["id"]
    A.delete_user_data(cn, uid); cn.commit(); cn.close()
    assert _q("SELECT id FROM notifications") == []


def test_notify_script_is_safe():
    js = open("static/js/notify.js", encoding="utf-8").read()
    assert "/api/notify" in js and "innerHTML" not in js and "eval(" not in js and "document.write" not in js
    assert len(re.findall(r"fetch\(", js)) == 2 and "http" not in "".join(re.findall(r"fetch\([^,]*", js))   # only this site: /api/notify and the page itself
    assert "prefers-reduced-motion" in open("static/css/style.css", encoding="utf-8").read()


def test_signature_changes_only_when_the_plans_page_would_look_different(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss, farmer = _user("boss@x.co"), _user("farmer@x.co")
    s0, a0 = _n(farmer)["sig"], _n(boss)["sig"]
    assert _n(farmer)["sig"] == s0 and _n(boss)["sig"] == a0                      # nothing happened -> same signature
    farmer.post("/plans/request", data={}, headers=H)
    s1, a1 = _n(farmer)["sig"], _n(boss)["sig"]
    assert s1 != s0 and a1 != a0 and "|a:" in a1 and "|a:" not in s1                # owner's signature also carries owner-only state
    boss.post("/admin/plan/grant", data={"email": "farmer@x.co", "days": "30"}, headers=H)
    s2 = _n(farmer)["sig"]
    assert s2 != s1 and _n(boss)["sig"] != a1
    farmer.get("/plans")                                                          # reading the notice must NOT change the signature
    assert _n(farmer)["sig"] == s2 and _n(farmer)["unread"] == 0
    boss.post("/admin/plan/revoke", data={"email": "farmer@x.co"}, headers=H)
    assert _n(farmer)["sig"] != s2


def test_live_regions_exist_and_the_script_swaps_them_safely(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss, farmer = _user("boss@x.co"), _user("farmer@x.co")
    pg = farmer.get("/plans").data.decode()
    assert 'data-live="plans-top"' in pg and 'data-live="plans-req"' in pg
    assert pg.count("<div") == pg.count("</div>")                                  # the new wrappers are balanced
    ad = boss.get("/admin").data.decode()
    assert 'data-live="admin-tiles"' in ad and 'data-live="admin-lists"' in ad and ad.count("<div") == ad.count("</div>")
    js = open("static/js/notify.js", encoding="utf-8").read()
    assert "refreshLive" in js and "replaceChildren" in js and "DOMParser" in js
    assert "'script'" in js and "never disturb typing" in js and "r.redirected" in js


def test_irrigation_page_never_calls_the_weather_service_itself(client, monkeypatch):
    import requests
    def boom(*a, **k): raise AssertionError("the irrigation page must use the shared cached weather")
    monkeypatch.setattr(requests, "get", boom)
    live = {"source": "live", "forecast": [{"rain": 6.5}, {"rain": 0.0}]}
    monkeypatch.setattr(A, "get_weather", lambda city="Chittagong": dict(live))
    import routes.irrigation as R
    monkeypatch.setattr(R, "get_weather", lambda city="Chittagong": dict(live))
    c = _user("irr@x.co")
    html = c.get("/irrigation").data.decode()
    assert "about 6.5 mm" in html
    live["forecast"] = [{"rain": 0.2}, {"rain": 0.1}]
    assert "No significant rain" in c.get("/irrigation").data.decode()
    live["source"] = "mock"                                                          # made-up weather must never produce a tip
    html = c.get("/irrigation").data.decode()
    assert "No significant rain" not in html and "about" not in html.split("irrigation may")[0][-5:]


def test_weather_is_served_stale_while_a_new_reading_loads_in_the_background(monkeypatch):
    import time as _t
    calls = []
    def fake(city="Chittagong"):
        calls.append(city); return {"source": "live", "temperature": 31, "forecast": []}
    monkeypatch.setattr(A, "_get_weather_uncached", fake)
    monkeypatch.setattr(A, "_wx_cache", {}); monkeypatch.setattr(A, "_wx_refreshing", set())
    A.get_weather("Testville"); assert len(calls) == 1
    A.get_weather("Testville"); assert len(calls) == 1                                # fresh: no second call
    A._wx_cache["testville"] = (_t.time() - 1200, {"source": "live", "temperature": 29, "forecast": []})
    got = A.get_weather("Testville")
    assert got["temperature"] == 29                                                    # old real reading shown at once
    for _ in range(50):
        if len(calls) == 2 and not A._wx_refreshing: break
        _t.sleep(0.05)
    assert len(calls) == 2 and A.get_weather("Testville")["temperature"] == 31         # refreshed behind the scenes
    # a failed refresh (mock result) must not replace a real reading
    A._wx_cache["testville"] = (_t.time() - 1200, {"source": "live", "temperature": 29, "forecast": []})
    monkeypatch.setattr(A, "_get_weather_uncached", lambda city="x": {"source": "mock", "temperature": 99, "forecast": []})
    A.get_weather("Testville")
    for _ in range(50):
        if not A._wx_refreshing: break
        _t.sleep(0.05)
    assert A._wx_cache["testville"][1]["temperature"] == 29
    # a reading older than an hour is not shown stale
    A._wx_cache["testville"] = (_t.time() - 4000, {"source": "live", "temperature": 29, "forecast": []})
    assert A.get_weather("Testville")["source"] == "mock"


def test_pro_users_are_not_told_to_press_i_want_pro(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss, farmer = _user("boss@x.co"), _user("farmer@x.co")
    assert "below." in farmer.get("/plans").data.decode() and "Nothing to do until the end date" not in farmer.get("/plans").data.decode()
    boss.post("/admin/plan/grant", data={"email": "farmer@x.co", "days": "30"}, headers=H)
    pg = farmer.get("/plans").data.decode()
    assert "Pro is switched on for the agreed days" not in pg and "Nothing to do until the end date" in pg and pg.count("<div") == pg.count("</div>")
