"""v66: cattle and goat records (groups, daily log, costs & sales, health reminders, weights, profit, offline, limits)."""
import datetime as dt
import re
from conftest import A, H
import livestock_calc as lc
import realdata
from test_v56 import _login


def _rows(sql, *a):
    cn = A.get_db(); r = cn.execute(sql, a).fetchall(); cn.close(); return r


def _day(n=2):
    return (realdata.bd_today() - dt.timedelta(days=n)).isoformat()


def _group(client, kind="dairy_cow", count="10", price="50000", name="G1", days=20):
    d = (realdata.bd_today() - dt.timedelta(days=days)).isoformat()
    client.post("/livestock/add", data={"name": name, "kind": kind, "start_date": d, "count": count, "unit_cost": price}, headers=H)
    return _rows("SELECT id FROM livestock_groups ORDER BY id DESC LIMIT 1")[0]["id"]


def _sync(client, entries):
    return client.post("/api/offline/sync", json={"entries": entries}, headers=H).get_json()


# ── arithmetic ────────────────────────────────────────────────────
def test_summary_arithmetic():
    g = {"kind": "dairy_cow", "start_date": "2026-01-01", "initial_count": 10, "unit_cost": 1000, "status": "open", "closed_date": ""}
    logs = [{"log_date": "2026-01-05", "deaths": 1, "births": 2, "feed_kg": 50, "milk_l": 40},
            {"log_date": "2026-01-06", "deaths": 0, "births": 0, "feed_kg": 50, "milk_l": 60}]
    money = [{"type": "expense", "category": "feed", "qty": 100, "amount": 5000, "rec_date": "2026-01-05", "weight_kg": 0},
             {"type": "income", "category": "milk", "qty": 90, "amount": 6300, "rec_date": "2026-01-10", "weight_kg": 0},
             {"type": "income", "category": "animals", "qty": 3, "amount": 30000, "rec_date": "2026-01-20", "weight_kg": 0}]
    health = [{"cost": 300, "next_due": "", "done": 0}]
    s = lc.summarize(g, logs, health, money, [], dt.date(2026, 2, 1))
    assert s["alive"] == 10 + 2 - 1 - 3 == 8 and s["deaths"] == 1 and s["births"] == 2 and s["sold_animals"] == 3
    assert s["total_cost"] == 10000 + 5000 + 300 and s["revenue"] == 36300 and s["profit"] == 21000
    assert s["milk_l"] == 100 and s["milk_sold_l"] == 90 and s["milk_price"] == 70.0


def test_gain_needs_two_weighings_and_only_beef_or_goat():
    g = {"kind": "fattening_cattle", "start_date": "2026-01-01", "initial_count": 4, "unit_cost": 0, "status": "open", "closed_date": ""}
    one = lc.summarize(g, [], [], [], [{"rec_date": "2026-01-10", "sample_n": 2, "avg_kg": 200}], dt.date(2026, 2, 1))
    assert one["gain_per_day"] is None and one["latest_weight_kg"] == 200
    two = lc.summarize(g, [], [], [], [{"rec_date": "2026-01-10", "sample_n": 2, "avg_kg": 200},
                                       {"rec_date": "2026-01-30", "sample_n": 2, "avg_kg": 220}], dt.date(2026, 2, 1))
    assert two["gain_per_day"] == 1.0


# ── pages and groups ──────────────────────────────────────────────
def test_pages_open_and_group_added(client):
    _login(client, "lv1@x.co")
    assert client.get("/livestock").status_code == 200
    gid = _group(client)
    for tab in ("overview", "daily", "money", "health", "weights"):
        assert client.get(f"/livestock/{gid}?tab={tab}").status_code == 200, tab
    assert client.get(f"/livestock/{gid}/report").status_code == 200
    r = client.get(f"/livestock/{gid}/export.csv")
    assert r.status_code == 200 and "text/csv" in r.headers["Content-Type"]
    html = client.get("/livestock").get_data(as_text=True)
    assert 'id="gf-livestock-ids"' in html and f'data-ids="{gid}"' in html


def test_add_group_validation(client):
    _login(client, "lv2@x.co")
    future = (realdata.bd_today() + dt.timedelta(days=3)).isoformat()
    client.post("/livestock/add", data={"name": "x", "kind": "dairy_cow", "start_date": future, "count": "5"}, headers=H)
    client.post("/livestock/add", data={"name": "x", "kind": "dragon", "start_date": _day(), "count": "5"}, headers=H)
    client.post("/livestock/add", data={"name": "", "kind": "goat", "start_date": _day(), "count": "5"}, headers=H)
    client.post("/livestock/add", data={"name": "x", "kind": "goat", "start_date": _day(), "count": "0"}, headers=H)
    assert _rows("SELECT id FROM livestock_groups") == []


def test_free_plan_allows_three_open_groups_pro_more(client):
    _login(client, "lv3@x.co")
    for i in range(3):
        _group(client, name="G%d" % i)
    assert len(_rows("SELECT id FROM livestock_groups")) == 3
    _group(client, name="G4")
    assert len(_rows("SELECT id FROM livestock_groups")) == 3                  # fourth refused
    gid = _rows("SELECT id FROM livestock_groups ORDER BY id LIMIT 1")[0]["id"]
    client.post(f"/livestock/{gid}/close", headers=H)                           # closing frees a place
    _group(client, name="G5")
    assert len(_rows("SELECT id FROM livestock_groups")) == 4


def test_other_users_group_is_404(client):
    _login(client, "lv4@x.co"); gid = _group(client)
    client.get("/logout")
    _login(client, "lv5@x.co")
    for path in (f"/livestock/{gid}", f"/livestock/{gid}/report", f"/livestock/{gid}/export.csv"):
        assert client.get(path).status_code == 404, path
    client.post(f"/livestock/{gid}/log", data={"log_date": _day(), "deaths": "1"}, headers=H)
    client.post(f"/livestock/{gid}/delete", headers=H)
    assert len(_rows("SELECT id FROM livestock_groups")) == 1 and _rows("SELECT id FROM livestock_logs") == []


# ── records and their rules ───────────────────────────────────────
def test_log_rules_and_births_change_alive(client):
    _login(client, "lv6@x.co"); gid = _group(client, count="5")
    p = f"/livestock/{gid}/log"
    client.post(p, data={"log_date": _day(), "deaths": "6"}, headers=H)                        # more than alive
    assert _rows("SELECT id FROM livestock_logs") == []
    client.post(p, data={"log_date": _day(), "births": "2", "deaths": "7"}, headers=H)         # 5 + 2 births = 7 alive
    assert len(_rows("SELECT id FROM livestock_logs")) == 1
    client.post(p, data={"log_date": _day(), "deaths": "1"}, headers=H)                        # now only 0 alive
    assert len(_rows("SELECT id FROM livestock_logs")) == 1
    client.post(p, data={"log_date": (realdata.bd_today() + dt.timedelta(days=1)).isoformat(), "feed_kg": "5"}, headers=H)
    client.post(p, data={"log_date": _day(30), "feed_kg": "5"}, headers=H)                     # before the group started
    client.post(p, data={"log_date": _day()}, headers=H)                                       # nothing to save
    assert len(_rows("SELECT id FROM livestock_logs")) == 1


def test_no_milk_for_beef_cattle_or_goats(client):
    _login(client, "lv7@x.co"); gid = _group(client, kind="fattening_cattle")
    client.post(f"/livestock/{gid}/log", data={"log_date": _day(), "milk_l": "9", "feed_kg": "3"}, headers=H)
    assert _rows("SELECT milk_l FROM livestock_logs")[0]["milk_l"] == 0
    client.post(f"/livestock/{gid}/money", data={"type": "income", "category": "milk", "rec_date": _day(), "amount": "500", "qty": "5"}, headers=H)
    assert _rows("SELECT id FROM livestock_money") == []
    assert "name=\"milk_l\"" not in client.get(f"/livestock/{gid}?tab=daily").get_data(as_text=True)


def test_animal_sales_and_costs(client):
    _login(client, "lv8@x.co"); gid = _group(client, count="4", price="1000")
    p = f"/livestock/{gid}/money"
    client.post(p, data={"type": "income", "category": "animals", "rec_date": _day(), "amount": "9000", "qty": "5"}, headers=H)   # too many
    client.post(p, data={"type": "income", "category": "animals", "rec_date": _day(), "amount": "9000"}, headers=H)               # no number
    assert _rows("SELECT id FROM livestock_money") == []
    client.post(p, data={"type": "income", "category": "animals", "rec_date": _day(), "amount": "9000", "qty": "2", "weight_kg": "300"}, headers=H)
    client.post(p, data={"type": "expense", "category": "feed", "rec_date": _day(), "amount": "800", "qty": "40"}, headers=H)
    client.post(p, data={"type": "expense", "category": "bogus", "rec_date": _day(), "amount": "800"}, headers=H)
    client.post(p, data={"type": "expense", "category": "feed", "rec_date": _day(), "amount": "-5"}, headers=H)
    assert len(_rows("SELECT id FROM livestock_money")) == 2
    s = lc.summarize(_rows("SELECT * FROM livestock_groups")[0], [], [], _rows("SELECT * FROM livestock_money"), [], realdata.bd_today())
    assert s["alive"] == 2 and s["sold_kg"] == 300 and s["price_per_kg"] == 30.0
    assert s["total_cost"] == 4000 + 800 and s["revenue"] == 9000 and s["profit"] == 4200


def test_health_reminders_use_only_the_farmers_dates(client):
    _login(client, "lv9@x.co"); gid = _group(client)
    soon = (realdata.bd_today() + dt.timedelta(days=3)).isoformat()
    client.post(f"/livestock/{gid}/health", data={"kind": "vaccine", "name": "Packet name", "rec_date": _day(), "cost": "100", "next_due": soon}, headers=H)
    client.post(f"/livestock/{gid}/health", data={"kind": "vaccine", "name": "Bad", "rec_date": _day(), "next_due": "2099-01-01"}, headers=H)
    assert len(_rows("SELECT id FROM livestock_health")) == 1
    html = client.get(f"/livestock/{gid}?tab=health").get_data(as_text=True)
    assert "Mark done" in html and "not medical advice" in html
    hid = _rows("SELECT id FROM livestock_health")[0]["id"]
    assert "Packet name" in client.get("/livestock").get_data(as_text=True)
    client.post(f"/livestock/{gid}/health/{hid}/done", headers=H)
    assert "Mark done" not in client.get(f"/livestock/{gid}?tab=health").get_data(as_text=True)


def test_weights_validation(client):
    _login(client, "lv10@x.co"); gid = _group(client, kind="goat")
    p = f"/livestock/{gid}/weight"
    client.post(p, data={"rec_date": _day(), "sample_n": "0", "avg_kg": "20"}, headers=H)
    client.post(p, data={"rec_date": _day(), "sample_n": "3", "avg_kg": "0"}, headers=H)
    client.post(p, data={"rec_date": _day(), "sample_n": "3", "avg_kg": "99999"}, headers=H)
    assert _rows("SELECT id FROM livestock_weights") == []
    client.post(p, data={"rec_date": _day(), "sample_n": "3", "avg_kg": "21.5"}, headers=H)
    assert _rows("SELECT avg_kg FROM livestock_weights")[0]["avg_kg"] == 21.5


# ── editing, deleting, group edits ────────────────────────────────
def test_edit_and_delete_rows(client):
    _login(client, "lv11@x.co"); gid = _group(client, count="10")
    client.post(f"/livestock/{gid}/log", data={"log_date": _day(), "deaths": "2", "milk_l": "30", "feed_kg": "8"}, headers=H)
    lid = _rows("SELECT id FROM livestock_logs")[0]["id"]
    assert client.get(f"/livestock/{gid}/row/log/{lid}/edit").status_code == 200
    client.post(f"/livestock/{gid}/row/log/{lid}/edit", data={"log_date": _day(), "deaths": "3", "milk_l": "35", "feed_kg": "9", "note": "fixed"}, headers=H)
    r = _rows("SELECT * FROM livestock_logs")[0]
    assert (r["deaths"], r["milk_l"], r["feed_kg"], r["note"]) == (3, 35, 9, "fixed") and len(_rows("SELECT id FROM livestock_logs")) == 1
    client.post(f"/livestock/{gid}/row/log/{lid}/edit", data={"log_date": _day(), "deaths": "11"}, headers=H)           # more than the 10 alive
    assert _rows("SELECT deaths FROM livestock_logs")[0]["deaths"] == 3
    client.post(f"/livestock/{gid}/row/log/{lid}/delete", headers=H)
    assert _rows("SELECT id FROM livestock_logs") == []


def test_money_edit_cannot_change_type(client):
    _login(client, "lv12@x.co"); gid = _group(client, count="10")
    client.post(f"/livestock/{gid}/money", data={"type": "income", "category": "milk", "rec_date": _day(), "amount": "700", "qty": "10"}, headers=H)
    mid = _rows("SELECT id FROM livestock_money")[0]["id"]
    client.post(f"/livestock/{gid}/row/money/{mid}/edit", data={"type": "expense", "rec_date": _day(), "category": "milk", "amount": "800", "qty": "10"}, headers=H)
    r = _rows("SELECT type, amount FROM livestock_money")[0]
    assert (r["type"], r["amount"]) == ("income", 800)


def test_group_edit_cannot_leave_impossible_numbers(client):
    _login(client, "lv13@x.co"); gid = _group(client, count="10")
    client.post(f"/livestock/{gid}/log", data={"log_date": _day(), "deaths": "4"}, headers=H)
    base = {"name": "G1", "kind": "dairy_cow", "start_date": _day(20), "count": "3", "unit_cost": "0"}
    client.post(f"/livestock/{gid}/edit", data=base, headers=H)                                  # 4 dead > 3 started
    assert _rows("SELECT initial_count FROM livestock_groups")[0]["initial_count"] == 10
    client.post(f"/livestock/{gid}/edit", data={**base, "count": "6", "name": "Renamed"}, headers=H)
    r = _rows("SELECT initial_count, name FROM livestock_groups")[0]
    assert (r["initial_count"], r["name"]) == (6, "Renamed")
    client.post(f"/livestock/{gid}/edit", data={**base, "count": "6", "start_date": _day(1)}, headers=H)   # record dated before it
    assert _rows("SELECT start_date FROM livestock_groups")[0]["start_date"] == _day(20)


def test_delete_group_removes_everything(client):
    _login(client, "lv14@x.co"); gid = _group(client)
    client.post(f"/livestock/{gid}/log", data={"log_date": _day(), "feed_kg": "5"}, headers=H)
    client.post(f"/livestock/{gid}/delete", headers=H)
    for t in ("livestock_groups", "livestock_logs"):
        assert _rows("SELECT id FROM %s" % t) == []


# ── offline ───────────────────────────────────────────────────────
def test_offline_entries_replay_once(client):
    _login(client, "lv15@x.co"); gid = _group(client)
    e = {"cid": "a1b2c3d4e5f60718", "kind": "livestock_log", "f": {"bid": str(gid), "log_date": _day(), "milk_l": "12", "feed_kg": "4"}}
    r = _sync(client, [e]); assert r["done"] == ["a1b2c3d4e5f60718"]
    _sync(client, [e])                                                                          # a retry is not saved twice
    assert len(_rows("SELECT id FROM livestock_logs")) == 1
    bad = {"cid": "ffffffffffffffff", "kind": "livestock_log", "f": {"bid": "999999", "log_date": _day(), "feed_kg": "4"}}
    r = _sync(client, [bad]); assert "ffffffffffffffff" not in r.get("done", [])
    assert len(_rows("SELECT id FROM livestock_logs")) == 1


def test_offline_cannot_write_into_another_users_group(client):
    _login(client, "lv16@x.co"); gid = _group(client)
    client.get("/logout"); _login(client, "lv17@x.co")
    _sync(client, [{"cid": "0123456789abcdef", "kind": "livestock_log", "f": {"bid": str(gid), "log_date": _day(), "feed_kg": "4"}}])
    assert _rows("SELECT id FROM livestock_logs") == []


def test_offline_scripts_know_livestock():
    js = open("static/js/offline-sync.js", encoding="utf-8").read()
    assert "(poultry|livestock)" in js and "(?:poultry|livestock)" in js
    sw = open("static/sw.js", encoding="utf-8").read()
    assert "'/livestock'" in sw and int(re.search(r"const VERSION = 'v(\d+)'", sw).group(1)) >= 16
    pat = re.search(r"POULTRY_OK = /(.*)/;", sw).group(1)
    ok = re.compile(pat.replace("\\/", "/"))
    for good in ("/livestock", "/livestock/7", "/livestock/7?tab=money", "/poultry/12?tab=daily"):
        assert ok.match(good), good
    for evil in ("/livestock/7/delete", "/livestock/../admin", "/livestock/7?tab=x"):
        assert not ok.match(evil), evil
    assert "gf-livestock-ids" in open("static/js/offline-warm.js", encoding="utf-8").read()


# ── account, dashboard, plans ─────────────────────────────────────
def test_export_and_account_delete_include_livestock(client):
    _login(client, "lv18@x.co"); gid = _group(client)
    client.post(f"/livestock/{gid}/log", data={"log_date": _day(), "feed_kg": "5"}, headers=H)
    data = client.get("/account/export").get_json()
    assert data["livestock_groups"] and data["livestock_daily_logs"]
    client.post("/profile", data={"action": "delete_account", "delete_password": "Gf-test-pw-91", "delete_confirm": "DELETE"}, headers=H)
    for t in ("livestock_groups", "livestock_logs", "livestock_health", "livestock_money", "livestock_weights"):
        assert _rows("SELECT id FROM %s" % t) == [], t


def test_dashboard_reminders_and_plans_row(client):
    _login(client, "lv19@x.co"); gid = _group(client)
    client.post(f"/livestock/{gid}/health", data={"kind": "checkup", "name": "Vet visit", "rec_date": _day(), "next_due": _day(-1) if False else realdata.bd_today().isoformat()}, headers=H)
    cn = A.get_db(); uid = cn.execute("SELECT id FROM users WHERE email='lv19@x.co'").fetchone()["id"]; cn.close()
    tasks = A.livestock_tasks(uid, "en")
    assert any(t["kind"] == "livestock_due" for t in tasks)
    plans = client.get("/plans").get_data(as_text=True)
    assert "Open cattle &amp; goat groups" in plans or "Open cattle & goat groups" in plans


def test_pages_have_no_inline_handlers_and_link_in_menu(client):
    _login(client, "lv20@x.co"); gid = _group(client)
    html = client.get("/dashboard").get_data(as_text=True)
    assert "/livestock" in html
    for path in ("/livestock", f"/livestock/{gid}", f"/livestock/{gid}?tab=money", f"/livestock/{gid}/report"):
        body = client.get(path).get_data(as_text=True)
        assert not re.search(r"\son(click|submit|change|load)\s*=", body), path


def test_no_medical_advice_text_in_templates():
    for f in ("livestock.html", "livestock_group.html", "livestock_report.html"):
        t = open("templates/" + f, encoding="utf-8").read().lower()
        for word in ("ivermectin", "albendazole", "fmd vaccine", "anthrax", "dose of", "mg/kg"):
            assert word not in t, (f, word)
