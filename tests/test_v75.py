"""v75: one dashboard per animal section, showing only that section's own records."""
import datetime as dt
import re
from conftest import A, H
import realdata
from test_v56 import _login


def _d(n=20):
    return (realdata.bd_today() - dt.timedelta(days=n)).isoformat()


def _sections(c, *keys):
    return c.post("/farm/setup", data={"sections": list(keys)}, headers=H)


def _batch(c, kind, name, count="100"):
    c.post("/poultry/add", data={"name": name, "kind": kind, "start_date": _d(), "count": count, "chick_price": "30"}, headers=H)


def _group(c, kind, name, count="10"):
    c.post("/livestock/add", data={"name": name, "kind": kind, "start_date": _d(), "count": count, "unit_cost": "9000"}, headers=H)


def _id(name):
    cn = A.get_db(); r = cn.execute("SELECT id FROM poultry_batches WHERE name=?", (name,)).fetchone(); cn.close(); return r["id"]


def test_login_required_and_unknown_or_off_sections_404(client):
    assert client.get("/section/duck/dashboard").status_code in (301, 302)
    _login(client, "sd1@x.co")
    _sections(client, "crop", "duck")
    assert client.get("/section/duck/dashboard").status_code == 200
    for k in ("crop", "bogus", "cattle", "goat", "chicken"):
        assert client.get("/section/%s/dashboard" % k).status_code == 404, k


def test_empty_state_offers_the_first_batch(client):
    _login(client, "sd2@x.co"); _sections(client, "crop", "goat")
    h = client.get("/section/goat/dashboard").get_data(as_text=True)
    assert "No group yet" in h and "/livestock#new" in h


def test_duck_dashboard_shows_only_duck_and_cattle_only_cattle(client):
    _login(client, "sd3@x.co"); _sections(client, "crop", "chicken", "duck", "cattle", "goat")
    _batch(client, "broiler", "ChickenBatchX"); _batch(client, "duck", "DuckBatchY")
    _group(client, "dairy_cow", "CowGroupP"); _group(client, "goat", "GoatGroupQ")
    d = client.get("/section/duck/dashboard").get_data(as_text=True)
    assert "DuckBatchY" in d and "ChickenBatchX" not in d and "CowGroupP" not in d and "GoatGroupQ" not in d
    c = client.get("/section/cattle/dashboard").get_data(as_text=True)
    assert "CowGroupP" in c and "GoatGroupQ" not in c and "DuckBatchY" not in c
    g = client.get("/section/goat/dashboard").get_data(as_text=True)
    assert "GoatGroupQ" in g and "CowGroupP" not in g


def test_totals_add_up_across_batches_of_the_same_section(client):
    _login(client, "sd4@x.co"); _sections(client, "crop", "chicken")
    _batch(client, "broiler", "A1", "100"); _batch(client, "layer", "A2", "50")
    h = client.get("/section/chicken/dashboard").get_data(as_text=True)
    assert "150" in h and "A1" in h and "A2" in h


def test_other_peoples_records_never_show(client):
    other = A.app.test_client(); _login(other, "sd5o@x.co"); _sections(other, "crop", "duck"); _batch(other, "duck", "SecretDuck")
    _login(client, "sd5@x.co"); _sections(client, "crop", "duck")
    assert "SecretDuck" not in client.get("/section/duck/dashboard").get_data(as_text=True)


def test_dashboard_is_the_home_and_sidebar_links_to_it(client):
    _login(client, "sd6@x.co"); _sections(client, "crop", "cattle")
    _group(client, "dairy_cow", "G6")
    client.get("/section/cattle")
    r = client.get("/dashboard")
    assert r.status_code == 302 and r.headers["Location"].endswith("/section/cattle/dashboard")
    h = client.get("/livestock").get_data(as_text=True)
    assert "/section/cattle/dashboard" in h and "Groups &amp; records" in h


def test_todo_lists_a_batch_with_no_record_today_and_only_own_section_reminders(client):
    _login(client, "sd7@x.co"); _sections(client, "crop", "duck", "chicken")
    _batch(client, "duck", "DuckZ"); _batch(client, "broiler", "ChickZ")
    did, cid = _id("DuckZ"), _id("ChickZ")
    soon = (realdata.bd_today() + dt.timedelta(days=2)).isoformat()
    client.post("/poultry/%d/health" % cid, data={"kind": "vaccine", "name": "OnlyChicken", "rec_date": _d(1), "next_due": soon}, headers=H)
    h = client.get("/section/duck/dashboard").get_data(as_text=True)
    assert "no record written today" in h and "OnlyChicken" not in h
    h2 = client.get("/section/chicken/dashboard").get_data(as_text=True)
    assert "OnlyChicken" in h2


def test_no_medical_advice_and_no_inline_handlers(client):
    _login(client, "sd8@x.co"); _sections(client, "crop", "cattle"); _group(client, "dairy_cow", "G8")
    h = client.get("/section/cattle/dashboard").get_data(as_text=True)
    assert not re.search(r"\son(click|submit|change|load)\s*=", h)
    assert "Ask your vet" not in h or "These dates" in h
    for bad in ("mg/kg", "dose", "antibiotic"):
        assert bad not in h.lower()
