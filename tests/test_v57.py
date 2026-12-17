import datetime as dt
from conftest import A, H
import poultry_calc as pc
import realdata
from test_v56 import _login, _batch


def _t():
    return realdata.bd_today()


def test_birds_cannot_be_dated_before_they_arrived_but_costs_can(client):
    _login(client)
    bid = _batch(client)                                   # arrived 20 days ago
    early = (_t() - dt.timedelta(days=22)).isoformat()
    client.post("/poultry/%d/log" % bid, data={"log_date": early, "deaths": "1"}, headers=H)
    client.post("/poultry/%d/weight" % bid, data={"rec_date": early, "sample_n": "5", "avg_g": "60"}, headers=H)
    client.post("/poultry/%d/money" % bid, data={"type": "income", "category": "birds", "rec_date": early, "amount": "100", "qty": "1"}, headers=H)
    client.post("/poultry/%d/money" % bid, data={"type": "expense", "category": "shed", "rec_date": early, "amount": "700"}, headers=H)
    client.post("/poultry/%d/health" % bid, data={"kind": "disinfect", "name": "Shed wash", "rec_date": early}, headers=H)
    cn = A.get_db()
    n = lambda t: cn.execute("SELECT COUNT(*) FROM " + t).fetchone()[0]
    assert (n("poultry_logs"), n("poultry_weights")) == (0, 0)
    assert n("poultry_money") == 1 and n("poultry_health") == 1
    cn.close()


def test_sale_by_weight_gives_real_feed_conversion_and_price_per_kg():
    b = {"kind": "broiler", "start_date": "2026-01-01", "initial_count": 100, "chick_cost": 50, "status": "closed", "closed_date": "2026-02-10"}
    logs = [{"log_date": "2026-01-10", "deaths": 4, "feed_kg": 300, "eggs": 0}]
    money = [{"type": "income", "category": "birds", "qty": 96, "weight_kg": 192, "amount": 28800, "rec_date": "2026-02-10"},
             {"type": "expense", "category": "feed", "qty": 400, "amount": 16000, "rec_date": "2026-01-02"}]
    s = pc.summarize(b, logs, [], money, [], __import__("datetime").date(2026, 2, 11))
    assert s["fcr_basis"] == "sold" and s["fcr"] == round(300 / 192, 2)
    assert s["price_per_kg"] == 150.0 and s["avg_sold_g"] == 2000
    assert s["feed_left_kg"] == 100.0 and s["cost_per_kg_sold"] == round((5000 + 16000) / 192, 2)
    assert s["alive"] == 0 and s["profit_per_bird"] == round((28800 - 21000) / 100, 2)


def test_old_rows_without_weight_column_still_work():
    b = {"kind": "broiler", "start_date": "2026-01-01", "initial_count": 10, "chick_cost": 10, "status": "open", "closed_date": ""}
    money = [{"type": "income", "category": "birds", "qty": 2, "amount": 200, "rec_date": "2026-01-20"}]   # no weight_kg key
    s = pc.summarize(b, [], [], money, [], __import__("datetime").date(2026, 1, 21))
    assert s["sold_kg"] == 0 and s["fcr"] is None


def test_egg_stock_and_series():
    b = {"kind": "layer", "start_date": "2026-01-01", "initial_count": 10, "chick_cost": 0, "status": "open", "closed_date": ""}
    logs = [{"log_date": "2026-03-01", "deaths": 0, "feed_kg": 1, "eggs": 8}, {"log_date": "2026-03-02", "deaths": 1, "feed_kg": 1, "eggs": 7}]
    money = [{"type": "income", "category": "eggs", "qty": 10, "amount": 120, "rec_date": "2026-03-02"}]
    d = __import__("datetime").date
    s = pc.summarize(b, logs, [], money, [], d(2026, 3, 3))
    assert s["eggs_left"] == 5 and s["egg_price"] == 12.0
    ser = s["series"]
    assert len(ser["labels"]) == 30 and sum(ser["eggs"]) == 15 and sum(ser["deaths"]) == 1


def test_meat_duck_has_no_egg_fields(client):
    _login(client)
    bid = _batch(client, kind="duck_meat")
    h = client.get("/poultry/%d?tab=daily" % bid).get_data(as_text=True)
    assert 'name="eggs"' not in h
    h = client.get("/poultry/%d?tab=money" % bid).get_data(as_text=True)
    assert 'name="weight_kg"' in h


def test_report_page_and_privacy(client):
    _login(client, "r1@x.co")
    bid = _batch(client)
    client.post("/poultry/%d/money" % bid, data={"type": "income", "category": "birds", "rec_date": _t().isoformat(),
                                                  "amount": "900", "qty": "10", "weight_kg": "18"}, headers=H)
    r = client.get("/poultry/%d/report" % bid)
    assert r.status_code == 200
    h = r.get_data(as_text=True)
    assert "B1" in h and "18 kg" in h and "has not been audited" in h
    c2 = A.app.test_client(); _login(c2, "r2@x.co")
    assert c2.get("/poultry/%d/report" % bid).status_code == 404


def test_dashboard_tasks_show_due_vaccine_and_missing_record(client):
    _login(client)
    bid = _batch(client)
    client.post("/poultry/%d/health" % bid, data={"kind": "vaccine", "name": "My vaccine", "rec_date": _t().isoformat(),
                                                  "next_due": (_t() + dt.timedelta(days=2)).isoformat()}, headers=H)
    cn = A.get_db(); uid = cn.execute("SELECT id FROM users").fetchone()["id"]; cn.close()
    kinds = {t["kind"]: t for t in A.poultry_tasks(uid, "en")}
    assert "My vaccine" in kinds["poultry_due"]["title"] and kinds["poultry_due"]["link"].endswith("tab=health")
    assert "poultry_log" in kinds
    client.post("/poultry/%d/log" % bid, data={"log_date": _t().isoformat(), "deaths": "0", "feed_kg": "5"}, headers=H)
    assert "poultry_log" not in {t["kind"] for t in A.poultry_tasks(uid, "en")}
    bn = A.poultry_tasks(uid, "bn")
    assert any("দিন" in t["detail"] or "আজ" in t["detail"] for t in bn)
    r = client.get("/api/today-tasks", headers={"X-GF-Fetch": "1"}).get_json()
    assert any(t["kind"] == "poultry_due" for t in r["tasks"])


def test_my_data_export_includes_poultry(client):
    _login(client)
    _batch(client)
    d = client.get("/account/export").get_json()
    assert len(d["poultry_batches"]) == 1 and "poultry_costs_and_sales" in d


def test_weight_column_exists_after_migration(client):
    cn = A.get_db()
    cols = [r[1] for r in cn.execute("PRAGMA table_info(poultry_money)").fetchall()]
    cn.close()
    assert "weight_kg" in cols


def test_changelog_has_v57_entry():
    import changelog
    assert any("Poultry" in r["title"] and "report" in (r["title"] + r["text"]).lower() for r in changelog.RELEASES[-3:])


def test_partly_weighed_sales_do_not_fake_a_feed_conversion():
    d = __import__("datetime").date
    b = {"kind": "broiler", "start_date": "2026-01-01", "initial_count": 100, "chick_cost": 0, "status": "open", "closed_date": ""}
    logs = [{"log_date": "2026-01-10", "deaths": 0, "feed_kg": 300, "eggs": 0}]
    money = [{"type": "income", "category": "birds", "qty": 20, "weight_kg": 40, "amount": 6000, "rec_date": "2026-02-01"},
             {"type": "income", "category": "birds", "qty": 30, "weight_kg": 0, "amount": 9000, "rec_date": "2026-02-02"}]
    s = pc.summarize(b, logs, [], money, [], d(2026, 2, 3))
    assert s["fcr"] is None and s["weighed_birds"] == 20 and s["sold_birds"] == 50      # no sample either, so no guess
    s2 = pc.summarize(b, logs, [], money, [{"rec_date": "2026-02-01", "avg_g": 2000}], d(2026, 2, 3))
    assert s2["fcr_basis"] == "sample"
