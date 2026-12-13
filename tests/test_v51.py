"""v51: weather warnings, sign-in history + new-device e-mail, session cap, newest-first updates."""
import os, time
import farm_tasks as FT
from conftest import A, H
from test_offline_sync import _user, _count

ROOT = os.path.dirname(os.path.dirname(__file__))
def _read(p): return open(os.path.join(ROOT, p), encoding="utf-8").read()
FARM = {"id": 1, "farm_name": "F", "crop_type": "Rice", "planting_date": "2026-11-01"}
def wx(**k):
    d = {"rain_mm": 0, "pop": 0, "temp_max": 28, "temp_min": 18, "humidity": 60, "wind_kmh": 10}; d.update(k); return d
def kinds(w, farm=FARM, lang="en"): return {t["kind"] for t in FT.build_tasks(farm, wx=w, today=FT.date(2026, 12, 13), lang=lang)}


def test_cold_spray_and_topdress_rules():
    assert "cold_alert" in kinds(wx(temp_min=8))
    assert "cold_alert" not in kinds(wx(temp_min=8), {**FARM, "crop_type": "Wheat"})        # winter crop likes cold
    assert "cold_alert" not in kinds(wx(temp_min=14))
    assert "spray_wait" in kinds(wx(wind_kmh=30)) and "spray_wait" in kinds(wx(rain_mm=3)) and "spray_wait" in kinds(wx(pop=0.7))
    assert "spray_wait" not in kinds(wx())
    f = {**FARM, "planting_date": "2026-11-02"}                                              # day 41: inside the rice top-dress window (39-44)
    assert "topdress" in kinds(wx(), f)
    k = kinds(wx(rain_mm=12), f)
    assert "topdress_wait" in k and "topdress" not in k


def test_weather_alerts_group_farms_and_texts_in_both_languages():
    farms = [{**FARM, "id": i, "farm_name": f"F{i}"} for i in (1, 2, 3)]
    ts = [t for f in farms for t in FT.build_tasks(f, wx=wx(temp_min=7, wind_kmh=30), today=FT.date(2026, 12, 13))]
    al = FT.weather_alerts(ts)
    assert [a["kind"] for a in al] == ["cold_alert", "spray_wait"] and al[0]["farms"] == ["F1", "F2", "F3"]
    bn = [t for t in FT.build_tasks(FARM, wx=wx(temp_min=7, wind_kmh=30), today=FT.date(2026, 12, 13), lang="bn") if t["kind"] in ("cold_alert", "spray_wait")]
    assert bn and all(any("ঀ" <= ch <= "৿" for ch in t["title"] + t["detail"]) for t in bn)
    assert "cold_alert" in A.PUSH_KINDS and "spray_wait" not in A.PUSH_KINDS


def test_today_tasks_api_returns_alerts_key(client):
    c, _ = _user("w51@x.co")
    r = c.get("/api/today-tasks", headers=H).get_json()
    assert "alerts" in r and isinstance(r["alerts"], list)


def test_sign_in_history_new_device_mail_and_signout_all(client, monkeypatch):
    sent = []
    monkeypatch.setattr(A, "send_new_device_email", lambda to, name, label, net: sent.append((to, label, net)) or True)
    c, _ = _user("h51@x.co")
    ua1 = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537", "X-Forwarded-For": "203.0.113.77"}
    ua2 = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) Chrome/120 Mobile Safari/537", "X-Forwarded-For": "198.51.100.9"}
    form = {"email": "h51@x.co", "password": "Gf-test-pw-91"}
    c.get("/logout")
    c.post("/login", data=form, headers={**H, **ua1}); assert sent == []                      # first ever device: no alert
    c.get("/logout")
    c.post("/login", data=form, headers={**H, **ua1}); assert sent == []                      # same device again: no alert
    c.get("/logout")
    c.post("/login", data=form, headers={**H, **ua2})
    assert len(sent) == 1 and sent[0][1] == "Chrome on Android" and sent[0][2] == "198.51.100.x"
    html = c.get("/profile").get_data(as_text=True)
    assert "Sign-in activity" in html and "Chrome on Android" in html and "Chrome on Windows" in html
    assert "203.0.113.77" not in html and "198.51.100.9" not in html                          # never the full address
    # sign out of all other devices: a second browser is logged out, this one stays
    other = A.app.test_client()
    other.post("/login", data=form, headers={**H, **ua1})
    assert other.get("/dashboard").status_code == 200
    r = c.post("/profile", data={"action": "signout_all"}, headers=H)
    assert r.status_code == 302 and c.get("/dashboard").status_code == 200
    assert other.get("/dashboard").status_code == 302


def test_events_capped_deleted_with_account_and_session_expires(client):
    c, _ = _user("e51@x.co")
    cn = A.get_db(); uid = cn.execute("SELECT id FROM users WHERE email='e51@x.co'").fetchone()["id"]
    for i in range(40):
        cn.execute("INSERT INTO login_events (user_id,method,device,device_id,net) VALUES (?,?,?,?,?)", (uid, "password", "X on Y", "d%d" % i, ""))
    cn.commit(); cn.close()
    c.get("/logout"); c.post("/login", data={"email": "e51@x.co", "password": "Gf-test-pw-91"}, headers=H)
    cn = A.get_db(); n = cn.execute("SELECT count(*) n FROM login_events WHERE user_id=?", (uid,)).fetchone()["n"]; cn.close()
    assert n == 30                                                                          # capped
    with c.session_transaction() as s: s["t0"] = int(time.time()) - 31 * 86400
    assert c.get("/dashboard").status_code == 302                                           # 31 days old: sign in again
    c.post("/login", data={"email": "e51@x.co", "password": "Gf-test-pw-91"}, headers=H)
    cn = A.get_db(); A.delete_user_data(cn, uid); cn.commit()
    assert cn.execute("SELECT count(*) n FROM login_events WHERE user_id=?", (uid,)).fetchone()["n"] == 0; cn.close()


def test_login_pages_not_cached_and_extra_header(client):
    r = client.get("/login")
    assert "no-store" in r.headers.get("Cache-Control", "") and r.headers.get("X-Permitted-Cross-Domain-Policies") == "none"


def test_device_label_and_coarse_net():
    assert A.device_label("Mozilla/5.0 (iPhone) Safari/604") == "Safari on iPhone/iPad"
    assert A.device_label("Mozilla/5.0 (Windows) Edg/120 Chrome/120") == "Edge on Windows"
    assert A.coarse_net("203.0.113.77") == "203.0.113.x" and A.coarse_net("2001:db8:1:2:3:4:5:6") == "2001:db8:1:2::"


def test_updates_page_newest_first_by_default(client):
    c, _ = _user("u51@x.co")
    html = c.get("/updates").get_data(as_text=True)
    assert 'class="upd-list rev"' in html and "newest first" in html and 'aria-pressed="true">' in html
    assert "newestFirst = true" in _read("static/js/updates.js")
    css = _read("static/css/style.css")
    assert ".net-pill .net-txt{display:none}" not in css and ".wx-alert" in css and ".si-list" in css


def test_client_ip_skips_internal_hosting_addresses(client):
    with A.app.test_request_context("/", headers={"X-Forwarded-For": "8.8.8.8, 10.26.214.7"}):
        assert A.client_ip() == "8.8.8.8"
    with A.app.test_request_context("/", headers={"X-Forwarded-For": "1.1.1.1"}):
        assert A.client_ip() == "1.1.1.1"
    with A.app.test_request_context("/", headers={"X-Forwarded-For": "10.1.1.1, 10.2.2.2"}):
        assert A.client_ip() == "10.2.2.2"                                    # nothing public: fall back, never crash
    with A.app.test_request_context("/", headers={"X-Forwarded-For": "spoof, 9.9.9.9"}):
        assert A.client_ip() == "9.9.9.9"


def test_client_ip_skips_cloudflare_and_cannot_be_forged(client):
    with A.app.test_request_context("/", headers={"X-Forwarded-For": "8.8.8.8, 172.71.124.40, 10.26.214.7"}):
        assert A.client_ip() == "8.8.8.8"                                      # visitor, then Cloudflare edge, then Render
    with A.app.test_request_context("/", headers={"X-Forwarded-For": "6.6.6.6, 8.8.8.8, 104.18.3.9, 10.0.0.2"}):
        assert A.client_ip() == "8.8.8.8"                                      # a forged leftmost entry is ignored
    with A.app.test_request_context("/", headers={"X-Forwarded-For": "2606:4700::1, 10.0.0.2"}):
        assert A.client_ip() == "10.0.0.2"                                     # only proxies in the chain: fall back to the last entry, no crash


def test_danger_zone_dark_override_present():
    css = _read("static/css/style.css")
    assert '[data-theme="dark"] [style*="#FFF5F5" i]' in css and '[data-theme="dark"] .btn-danger' in css
