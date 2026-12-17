import datetime as dt
from conftest import A, H
import poultry_calc as pc
import realdata


def _login(client, email="p@x.co"):
    client.post("/register", data={"name": "P", "email": email, "password": "Gf-test-pw-91", "confirm": "Gf-test-pw-91"}, headers=H)


def _batch(client, kind="broiler", count="100", price="40"):
    d = (realdata.bd_today() - dt.timedelta(days=20)).isoformat()
    client.post("/poultry/add", data={"name": "B1", "kind": kind, "start_date": d, "count": count, "chick_price": price}, headers=H)
    cn = A.get_db(); bid = cn.execute("SELECT id FROM poultry_batches ORDER BY id DESC LIMIT 1").fetchone()["id"]; cn.close()
    return bid


def test_summary_arithmetic():
    b = {"kind": "broiler", "start_date": "2026-01-01", "initial_count": 100, "chick_cost": 40, "status": "open", "closed_date": ""}
    logs = [{"log_date": "2026-01-05", "deaths": 4, "feed_kg": 50, "eggs": 0}, {"log_date": "2026-01-06", "deaths": 1, "feed_kg": 50, "eggs": 0}]
    money = [{"type": "expense", "category": "feed", "qty": 100, "amount": 5000, "rec_date": "2026-01-05"},
             {"type": "income", "category": "birds", "qty": 90, "amount": 20000, "rec_date": "2026-01-30"}]
    health = [{"cost": 300, "next_due": "", "done": 0}]
    w = [{"rec_date": "2026-01-29", "avg_g": 2000}]
    s = pc.summarize(b, logs, health, money, w, dt.date(2026, 2, 1))
    assert s["alive"] == 5 and s["deaths"] == 5 and s["mortality_pct"] == 5.0
    assert s["total_cost"] == 4000 + 5000 + 300 and s["revenue"] == 20000 and s["profit"] == 10700
    assert s["fcr"] == round(100 / (2.0 * 95), 2)
    assert s["hen_day_pct"] is None and s["breakeven_per_bird"] is None      # profit already positive


def test_layer_hen_day_and_breakeven():
    b = {"kind": "layer", "start_date": "2026-01-01", "initial_count": 10, "chick_cost": 100, "status": "open", "closed_date": ""}
    logs = [{"log_date": "2026-03-01", "deaths": 0, "feed_kg": 1, "eggs": 5}, {"log_date": "2026-03-02", "deaths": 0, "feed_kg": 1, "eggs": 5}]
    s = pc.summarize(b, logs, [], [], [], dt.date(2026, 3, 3))
    assert s["hen_day_pct"] == 50.0 and s["cost_per_egg"] == 100.0
    assert s["breakeven_per_bird"] == 100.0


def test_reminders_only_pending_and_near():
    today = dt.date(2026, 5, 10)
    rows = [{"next_due": "2026-05-08", "done": 0}, {"next_due": "2026-05-10", "done": 0}, {"next_due": "2026-05-15", "done": 0},
            {"next_due": "2026-05-30", "done": 0}, {"next_due": "2026-05-09", "done": 1}, {"next_due": "", "done": 0}]
    r = pc.reminders(rows, today)
    assert [x[1] for x in r] == ["overdue", "today", "soon"]


def test_pages_and_flow(client):
    _login(client)
    assert client.get("/poultry").status_code == 200
    bid = _batch(client)
    for tab in pc.KINDS and ("overview", "daily", "money", "health", "weights", "nonsense"):
        r = client.get("/poultry/%d?tab=%s" % (bid, tab)); assert r.status_code == 200, tab
    today = realdata.bd_today().isoformat()
    client.post("/poultry/%d/log" % bid, data={"log_date": today, "deaths": "3", "feed_kg": "20"}, headers=H)
    client.post("/poultry/%d/money" % bid, data={"type": "expense", "category": "feed", "rec_date": today, "amount": "1000", "qty": "50"}, headers=H)
    client.post("/poultry/%d/money" % bid, data={"type": "income", "category": "birds", "rec_date": today, "amount": "9000", "qty": "50"}, headers=H)
    client.post("/poultry/%d/health" % bid, data={"kind": "vaccine", "name": "Test vaccine", "rec_date": today, "cost": "200",
                                                  "next_due": today}, headers=H)
    client.post("/poultry/%d/weight" % bid, data={"rec_date": today, "sample_n": "10", "avg_g": "1500"}, headers=H)
    html = client.get("/poultry/%d" % bid).get_data(as_text=True)
    assert "Test vaccine" in html and "47" in html and "due today" in html
    assert "Test vaccine" in client.get("/poultry").get_data(as_text=True)
    cn = A.get_db(); hid = cn.execute("SELECT id FROM poultry_health").fetchone()["id"]; cn.close()
    client.post("/poultry/%d/health/%d/done" % (bid, hid), headers=H)
    assert "due today" not in client.get("/poultry/%d" % bid).get_data(as_text=True)
    csv = client.get("/poultry/%d/export.csv" % bid)
    assert csv.status_code == 200 and b"Test vaccine" in csv.data and b"Profit / loss" in csv.data


def test_cannot_overspend_birds_or_future_dates(client):
    _login(client)
    bid = _batch(client, count="10")
    today = realdata.bd_today()
    client.post("/poultry/%d/log" % bid, data={"log_date": today.isoformat(), "deaths": "11"}, headers=H)
    client.post("/poultry/%d/log" % bid, data={"log_date": (today + dt.timedelta(days=3)).isoformat(), "deaths": "1"}, headers=H)
    client.post("/poultry/%d/money" % bid, data={"type": "income", "category": "birds", "rec_date": today.isoformat(), "amount": "500", "qty": "11"}, headers=H)
    client.post("/poultry/%d/money" % bid, data={"type": "income", "category": "birds", "rec_date": today.isoformat(), "amount": "500"}, headers=H)
    cn = A.get_db()
    assert cn.execute("SELECT COUNT(*) FROM poultry_logs").fetchone()[0] == 0
    assert cn.execute("SELECT COUNT(*) FROM poultry_money").fetchone()[0] == 0
    cn.close()


def test_other_users_cannot_see_or_change_a_batch(client):
    _login(client, "a@x.co"); bid = _batch(client)
    c2 = A.app.test_client(); _login(c2, "b@x.co")
    today = realdata.bd_today().isoformat()
    assert c2.get("/poultry/%d" % bid).status_code == 404
    assert c2.get("/poultry/%d/export.csv" % bid).status_code == 404
    assert c2.post("/poultry/%d/log" % bid, data={"log_date": today, "deaths": "1"}, headers=H).status_code == 404
    assert c2.post("/poultry/%d/delete" % bid, headers=H).status_code == 404
    cn = A.get_db(); assert cn.execute("SELECT COUNT(*) FROM poultry_batches").fetchone()[0] == 1; cn.close()


def test_login_needed_and_account_delete_removes_rows(client):
    assert client.get("/poultry").status_code == 302
    _login(client); bid = _batch(client)
    client.post("/poultry/%d/weight" % bid, data={"rec_date": realdata.bd_today().isoformat(), "sample_n": "5", "avg_g": "800"}, headers=H)
    cn = A.get_db(); uid = cn.execute("SELECT id FROM users WHERE email='p@x.co'").fetchone()["id"]
    A.delete_user_data(cn, uid); cn.commit()
    for t in ("poultry_batches", "poultry_logs", "poultry_money", "poultry_health", "poultry_weights"):
        assert cn.execute("SELECT COUNT(*) FROM " + {"poultry_batches": "poultry_batches", "poultry_logs": "poultry_logs", "poultry_money": "poultry_money", "poultry_health": "poultry_health", "poultry_weights": "poultry_weights"}[t]).fetchone()[0] == 0
    cn.close()


def test_bangla_page_has_bangla_labels(client):
    _login(client); bid = _batch(client)
    client.get("/set-lang/bn") if False else None
    with client.session_transaction() as s:
        s["lang"] = "bn"
    h = client.get("/poultry/%d?tab=daily" % bid).get_data(as_text=True)
    assert "আজকের হিসাব" in h and "Today's record" not in h


def test_no_vaccine_schedule_or_advice_is_built_in():
    import pathlib
    src = (pathlib.Path(A.__file__).parent / "poultry_calc.py").read_text(encoding="utf-8").lower()
    for word in ("ranikhet", "gumboro", "newcastle", "hexaconazole", "dose"):
        assert word not in src


def test_changelog_has_poultry_entry():
    import changelog
    assert any("Poultry" in r["title"] for r in changelog.RELEASES)
