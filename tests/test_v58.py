"""v58: edit poultry records, and poultry entries written offline (replayed through /api/offline/sync)."""
import datetime as dt
import re
from conftest import A, H
import realdata
from test_v56 import _login, _batch


def _rows(sql, *a):
    cn = A.get_db(); r = cn.execute(sql, a).fetchall(); cn.close(); return r


def _day(n=2):
    return (realdata.bd_today() - dt.timedelta(days=n)).isoformat()


def _sync(client, entries):
    return client.post("/api/offline/sync", json={"entries": entries}, headers=H).get_json()


# ── editing ───────────────────────────────────────────────────────
def test_edit_log_money_health_weight(client):
    _login(client, "e1@x.co"); bid = _batch(client)
    client.post(f"/poultry/{bid}/log", data={"log_date": _day(), "deaths": "3", "feed_kg": "10"}, headers=H)
    client.post(f"/poultry/{bid}/money", data={"type": "expense", "category": "feed", "rec_date": _day(), "amount": "500", "qty": "20"}, headers=H)
    client.post(f"/poultry/{bid}/health", data={"kind": "vaccine", "name": "X", "rec_date": _day(), "cost": "10"}, headers=H)
    client.post(f"/poultry/{bid}/weight", data={"rec_date": _day(), "sample_n": "10", "avg_g": "500"}, headers=H)
    lid = _rows("SELECT id FROM poultry_logs")[0]["id"]; mid = _rows("SELECT id FROM poultry_money")[0]["id"]
    hid = _rows("SELECT id FROM poultry_health")[0]["id"]; wid = _rows("SELECT id FROM poultry_weights")[0]["id"]
    for kind, rid in (("log", lid), ("money", mid), ("health", hid), ("weight", wid)):
        assert client.get(f"/poultry/{bid}/row/{kind}/{rid}/edit").status_code == 200
    client.post(f"/poultry/{bid}/row/log/{lid}/edit", data={"log_date": _day(), "deaths": "5", "feed_kg": "12.5", "note": "fixed"}, headers=H)
    r = _rows("SELECT * FROM poultry_logs")[0]
    assert (r["deaths"], r["feed_kg"], r["note"]) == (5, 12.5, "fixed")
    client.post(f"/poultry/{bid}/row/money/{mid}/edit", data={"rec_date": _day(), "category": "medicine", "amount": "650", "qty": "0"}, headers=H)
    m = _rows("SELECT * FROM poultry_money")[0]
    assert (m["amount"], m["category"], m["type"]) == (650, "medicine", "expense")
    client.post(f"/poultry/{bid}/row/weight/{wid}/edit", data={"rec_date": _day(), "sample_n": "12", "avg_g": "640"}, headers=H)
    assert _rows("SELECT avg_g FROM poultry_weights")[0]["avg_g"] == 640
    assert len(_rows("SELECT id FROM poultry_logs")) == 1                    # edited, not duplicated


def test_edit_cannot_change_type_and_obeys_alive_limit(client):
    _login(client, "e2@x.co"); bid = _batch(client, count="50")
    client.post(f"/poultry/{bid}/money", data={"type": "income", "category": "birds", "rec_date": _day(), "amount": "9000", "qty": "40"}, headers=H)
    mid = _rows("SELECT id FROM poultry_money")[0]["id"]
    # 50 started, 40 sold: raising the sale to 50 is fine (the old 40 is given back), 51 is not
    client.post(f"/poultry/{bid}/row/money/{mid}/edit", data={"rec_date": _day(), "category": "birds", "amount": "9000", "qty": "51"}, headers=H)
    assert _rows("SELECT qty FROM poultry_money")[0]["qty"] == 40
    client.post(f"/poultry/{bid}/row/money/{mid}/edit", data={"rec_date": _day(), "category": "birds", "amount": "9500", "qty": "50"}, headers=H)
    assert _rows("SELECT qty, amount FROM poultry_money")[0]["qty"] == 50
    # a hidden "type" field cannot turn income into an expense
    client.post(f"/poultry/{bid}/row/money/{mid}/edit", data={"type": "expense", "rec_date": _day(), "category": "birds", "amount": "9500", "qty": "50"}, headers=H)
    assert _rows("SELECT type FROM poultry_money")[0]["type"] == "income"


def test_edit_other_users_row_is_404_and_unchanged(client):
    _login(client, "e3@x.co"); bid = _batch(client)
    client.post(f"/poultry/{bid}/log", data={"log_date": _day(), "deaths": "1", "feed_kg": "5"}, headers=H)
    lid = _rows("SELECT id FROM poultry_logs")[0]["id"]
    client.get("/logout")
    _login(client, "e4@x.co")
    assert client.get(f"/poultry/{bid}/row/log/{lid}/edit").status_code == 404
    assert client.post(f"/poultry/{bid}/row/log/{lid}/edit", data={"log_date": _day(), "deaths": "9", "feed_kg": "1"}, headers=H).status_code == 404
    assert _rows("SELECT deaths FROM poultry_logs")[0]["deaths"] == 1
    assert client.get(f"/poultry/{bid}/row/bogus/{lid}/edit").status_code == 404


def test_health_edit_new_due_date_brings_reminder_back(client):
    _login(client, "e5@x.co"); bid = _batch(client)
    due = (realdata.bd_today() + dt.timedelta(days=2)).isoformat()
    client.post(f"/poultry/{bid}/health", data={"kind": "vaccine", "name": "V", "rec_date": _day(), "next_due": due}, headers=H)
    hid = _rows("SELECT id FROM poultry_health")[0]["id"]
    client.post(f"/poultry/{bid}/health/{hid}/done", data={}, headers=H)
    assert _rows("SELECT done FROM poultry_health")[0]["done"] == 1
    client.post(f"/poultry/{bid}/row/health/{hid}/edit", data={"kind": "vaccine", "name": "V2", "rec_date": _day(), "next_due": due}, headers=H)
    assert _rows("SELECT done FROM poultry_health")[0]["done"] == 1          # same due date: stays done
    new_due = (realdata.bd_today() + dt.timedelta(days=5)).isoformat()
    client.post(f"/poultry/{bid}/row/health/{hid}/edit", data={"kind": "vaccine", "name": "V2", "rec_date": _day(), "next_due": new_due}, headers=H)
    assert _rows("SELECT done FROM poultry_health")[0]["done"] == 0


def test_batch_edit_cannot_strand_records(client):
    _login(client, "e6@x.co"); bid = _batch(client, count="100")
    client.post(f"/poultry/{bid}/log", data={"log_date": _day(3), "deaths": "10", "feed_kg": "5"}, headers=H)
    start = _rows("SELECT start_date FROM poultry_batches")[0]["start_date"]
    base = {"name": "B1", "kind": "broiler", "chick_price": "40", "start_date": start}
    client.post(f"/poultry/{bid}/edit", data={**base, "count": "5"}, headers=H)             # fewer birds than the 10 dead
    assert _rows("SELECT initial_count FROM poultry_batches")[0]["initial_count"] == 100
    client.post(f"/poultry/{bid}/edit", data={**base, "count": "100", "start_date": _day(1)}, headers=H)   # starts after a record
    assert _rows("SELECT start_date FROM poultry_batches")[0]["start_date"] == start
    client.post(f"/poultry/{bid}/edit", data={**base, "count": "80"}, headers=H)
    assert _rows("SELECT initial_count FROM poultry_batches")[0]["initial_count"] == 80


def test_edit_links_on_every_tab(client):
    _login(client, "e7@x.co"); bid = _batch(client)
    client.post(f"/poultry/{bid}/log", data={"log_date": _day(), "deaths": "1"}, headers=H)
    client.post(f"/poultry/{bid}/weight", data={"rec_date": _day(), "sample_n": "5", "avg_g": "300"}, headers=H)
    for tab in ("daily", "weights"):
        html = client.get(f"/poultry/{bid}?tab={tab}").get_data(as_text=True)
        assert re.search(r'href="/poultry/%d/row/(log|weight)/\d+/edit"' % bid, html)
    assert 'id="gf-poultry-ids" data-ids="%d"' % bid in client.get(f"/poultry/{bid}").get_data(as_text=True)


# ── offline entries ───────────────────────────────────────────────
def test_offline_poultry_entries_sync_and_are_idempotent(client):
    _login(client, "o1@x.co"); bid = _batch(client)
    e = [{"cid": "log-aaaaaaaa-0001", "kind": "poultry_log", "f": {"bid": str(bid), "log_date": _day(), "deaths": "2", "feed_kg": "8"}},
         {"cid": "mon-aaaaaaaa-0002", "kind": "poultry_money", "f": {"bid": str(bid), "type": "expense", "category": "feed", "rec_date": _day(), "amount": "700"}},
         {"cid": "hea-aaaaaaaa-0003", "kind": "poultry_health", "f": {"bid": str(bid), "kind": "vaccine", "name": "V", "rec_date": _day()}},
         {"cid": "wei-aaaaaaaa-0004", "kind": "poultry_weight", "f": {"bid": str(bid), "rec_date": _day(), "sample_n": "10", "avg_g": "450"}}]
    r = _sync(client, e)
    assert sorted(r["done"]) == sorted(x["cid"] for x in e) and r["rejected"] == []
    r2 = _sync(client, e)                                                    # a retry saves nothing twice
    assert len(r2["done"]) == 4
    assert len(_rows("SELECT id FROM poultry_logs")) == 1 and len(_rows("SELECT id FROM poultry_money")) == 1
    assert len(_rows("SELECT id FROM poultry_health")) == 1 and len(_rows("SELECT id FROM poultry_weights")) == 1


def test_offline_entries_follow_the_same_rules(client):
    _login(client, "o2@x.co"); bid = _batch(client, count="20")
    bad = [
        {"cid": "bad-aaaaaaaa-0001", "kind": "poultry_log", "f": {"bid": str(bid), "log_date": _day(), "deaths": "21"}},            # more than alive
        {"cid": "bad-aaaaaaaa-0002", "kind": "poultry_log", "f": {"bid": str(bid), "log_date": "2999-01-01", "deaths": "1"}},        # future
        {"cid": "bad-aaaaaaaa-0003", "kind": "poultry_money", "f": {"bid": str(bid), "type": "income", "category": "birds", "rec_date": _day(), "amount": "100", "qty": "99"}},
        {"cid": "bad-aaaaaaaa-0004", "kind": "poultry_log", "f": {"bid": "999999", "log_date": _day(), "deaths": "1"}},               # no such batch
        {"cid": "bad-aaaaaaaa-0005", "kind": "poultry_log", "f": {"log_date": _day(), "deaths": "1"}},                               # no batch at all
    ]
    r = _sync(client, bad)
    assert r["done"] == [] and len(r["rejected"]) == 5
    assert _rows("SELECT id FROM poultry_logs") == [] and _rows("SELECT id FROM poultry_money") == []


def test_offline_cannot_write_into_another_users_batch(client):
    _login(client, "o3@x.co"); bid = _batch(client)
    client.get("/logout")
    _login(client, "o4@x.co")
    r = _sync(client, [{"cid": "evil-aaaaaaaa-001", "kind": "poultry_log", "f": {"bid": str(bid), "log_date": _day(), "deaths": "1", "feed_kg": "1"}}])
    assert r["done"] == [] and len(r["rejected"]) == 1
    assert _rows("SELECT id FROM poultry_logs") == []


def test_offline_queue_order_is_respected_on_replay(client):
    """Two entries queued offline in order: the second depends on the first (sell 15 of 20 alive, then 6 more is too many)."""
    _login(client, "o5@x.co"); bid = _batch(client, count="20")
    mk = lambda cid, q: {"cid": cid, "kind": "poultry_money", "f": {"bid": str(bid), "type": "income", "category": "birds", "rec_date": _day(), "amount": "1000", "qty": q}}
    r = _sync(client, [mk("ord-aaaaaaaa-0001", "15"), mk("ord-aaaaaaaa-0002", "6")])
    assert r["done"] == ["ord-aaaaaaaa-0001"] and r["rejected"][0]["cid"] == "ord-aaaaaaaa-0002"


def test_fetch_header_returns_json_and_form_still_redirects(client):
    _login(client, "o6@x.co"); bid = _batch(client)
    ok = client.post(f"/poultry/{bid}/log", data={"log_date": _day(), "deaths": "1", "cid": "web-aaaaaaaa-0001"}, headers={**H, "X-GF-Fetch": "1"})
    assert ok.status_code == 200 and ok.get_json()["ok"] is True
    again = client.post(f"/poultry/{bid}/log", data={"log_date": _day(), "deaths": "1", "cid": "web-aaaaaaaa-0001"}, headers={**H, "X-GF-Fetch": "1"})
    assert again.status_code == 200 and len(_rows("SELECT id FROM poultry_logs")) == 1     # same cid: not saved twice
    bad = client.post(f"/poultry/{bid}/log", data={"log_date": "2999-01-01", "deaths": "1"}, headers={**H, "X-GF-Fetch": "1"})
    assert bad.status_code == 400 and bad.get_json()["ok"] is False
    plain = client.post(f"/poultry/{bid}/log", data={"log_date": _day(), "deaths": "1"}, headers=H)
    assert plain.status_code == 302


def test_client_scripts_know_poultry():
    js = open("static/js/offline-sync.js", encoding="utf-8").read()
    assert "(poultry|livestock)" in js and "f.bid" in js and "(poultry|livestock)\\/\\d+$" in js
    sw = open("static/sw.js", encoding="utf-8").read()
    assert "POULTRY_OK" in sw and int(re.search(r"const VERSION = 'v(\d+)'", sw).group(1)) >= 13
    warm = open("static/js/offline-warm.js", encoding="utf-8").read()
    assert "gf-poultry-ids" in warm and "runPoultry" in warm
    # the service worker only accepts exact poultry paths from the page
    pat = re.search(r"POULTRY_OK = /(.*)/;", sw).group(1)
    ok = re.compile(pat.replace("\\/", "/"))
    for good in ("/poultry", "/poultry/12", "/poultry/12?tab=daily"):
        assert ok.match(good)
    for evil in ("/poultry/12/delete", "/poultry/../admin", "/poultry/12?tab=x", "/poultry/1?tab=daily&x=1", "/admin"):
        assert not ok.match(evil)
