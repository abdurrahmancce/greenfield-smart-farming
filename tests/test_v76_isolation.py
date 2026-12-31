"""v76: a second signed-in user can neither read nor change the first user's records through any route that takes an id."""
import datetime as dt
import re
from conftest import A, H
import realdata
from test_v56 import _login

MARK = "ZQXMARKER"
TABLES = ("farms", "poultry_batches", "poultry_logs", "poultry_money", "poultry_health", "poultry_weights",
          "livestock_groups", "livestock_logs", "livestock_money", "livestock_health", "livestock_weights",
          "saved_plans", "plan_requests", "notifications")


def _d(n=20):
    return (realdata.bd_today() - dt.timedelta(days=n)).isoformat()


def _counts(uid):
    cn = A.get_db(); out = {}
    for t in TABLES:
        try:
            out[t] = cn.execute("SELECT COUNT(*) AS n FROM %s WHERE user_id=?" % t, (uid,)).fetchone()["n"]
        except Exception:
            out[t] = None
    cn.close(); return out


def _snap():
    cn = A.get_db(); out = []
    for t in TABLES:
        try:
            out.append([tuple(dict(r).items()) for r in cn.execute("SELECT * FROM %s ORDER BY id" % t).fetchall()])
        except Exception:
            out.append(None)
    cn.close(); return out


def _seed(c):
    c.post("/farms/add", data={"farm_name": MARK + "farm", "crop_type": "Rice", "location": "Dhaka", "planting_date": "2026-01-01", "area": "2"}, headers=H)
    c.post("/poultry/add", data={"name": MARK + "b", "kind": "broiler", "start_date": _d(), "count": "50", "chick_price": "30"}, headers=H)
    c.post("/poultry/1/daily", data={"log_date": _d(1), "deaths": "1", "feed_kg": "5"}, headers=H)
    c.post("/poultry/1/money", data={"rec_date": _d(1), "type": "expense", "category": "feed", "amount": "100"}, headers=H)
    c.post("/livestock/add", data={"name": MARK + "g", "kind": "goat", "start_date": _d(), "count": "5", "unit_cost": "9000"}, headers=H)
    c.post("/livestock/1/daily", data={"log_date": _d(1), "deaths": "0", "feed_kg": "3"}, headers=H)


def test_second_user_cannot_touch_any_id_route(client):
    a = client; _login(a, "iso-a@x.co"); _seed(a)
    cn = A.get_db(); uid_a = cn.execute("SELECT id FROM users WHERE email=?", ("iso-a@x.co",)).fetchone()["id"]; cn.close()
    before = _counts(uid_a)
    assert before["poultry_batches"] == 1 and before["livestock_groups"] == 1 and before["farms"] == 1
    snap = _snap()
    b = A.app.test_client(); _login(b, "iso-b@x.co")
    leaks, rules = [], 0
    for r in A.app.url_map.iter_rules():
        params = [x for x in r.arguments]
        if not params or r.endpoint == "static":
            continue
        for i in range(1, 4):
            vals = {}
            for p in params:
                conv = r._converters[p].__class__.__name__
                vals[p] = i if conv == "IntegerConverter" else ("row" if p in ("kind", "table") else "x")
            try:
                url = A.app.url_map.bind("localhost").build(r.endpoint, vals)
            except Exception:
                continue
            if "/admin" in url or "/api/cron" in url:
                continue
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                rules += 1
                resp = b.get(url) if m == "GET" else b.post(url, data={"name": "hacked", "amount": "1", "deaths": "1", "count": "1"}, headers=H)
                body = resp.get_data(as_text=True)
                if resp.status_code == 200 and MARK in body:
                    leaks.append((m, url, resp.status_code))
                if resp.status_code >= 500:
                    leaks.append((m, url, resp.status_code, "server error"))
    assert rules > 20
    assert not leaks, leaks
    assert _counts(uid_a) == before
    assert _snap() == snap                              # no row of A's was edited, closed or marked done
    cn = A.get_db()
    assert cn.execute("SELECT COUNT(*) AS n FROM poultry_batches WHERE name=?", ("hacked",)).fetchone()["n"] == 0
    cn.close()
