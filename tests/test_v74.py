"""v74: one Pro plan per farm section (crop, chicken, duck, cattle, goat), and New farm / batch / group from See your farm."""
import datetime as dt
from conftest import A, H
import plans as pl
import realdata
import app as app_mod
from test_v56 import _login


def _day(n=20):
    return (realdata.bd_today() - dt.timedelta(days=n)).isoformat()


def _boss(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    _login(client, "boss@x.co")
    return client


def _info(email):
    cn = A.get_db(); uid = cn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]
    i = A.plan_info(cn, uid, False); cn.close(); return i


def _grant(boss, email, section, days="30"):
    return boss.post("/admin/plan/grant", data={"email": email, "section": section, "days": days}, headers=H)


def _open_batches(c, kind, n):
    for i in range(n):
        c.post("/poultry/add", data={"name": "B%s%d" % (kind, i), "kind": kind, "start_date": _day(), "count": "10", "chick_price": "5"}, headers=H)


def test_pro_in_one_section_leaves_the_others_free(client, monkeypatch):
    boss = _boss(client, monkeypatch)
    farmer = A.app.test_client(); _login(farmer, "f1@x.co")
    _grant(boss, "f1@x.co", "duck")
    i = _info("f1@x.co")
    assert i["sec"]["duck"]["pro"] and not i["sec"]["chicken"]["pro"] and not i["sec"]["cattle"]["pro"] and not i["crop_pro"]
    assert i["pro"] and i["limits"]["scans_per_day"] == pl.FREE["scans_per_day"]        # crop is still Free
    assert A.unit_limit(i, "duck") == pl.PRO["poultry_batches"] and A.unit_limit(i, "chicken") == pl.FREE["poultry_batches"]


def test_all_sections_plan_still_works_and_covers_everything(client, monkeypatch):
    boss = _boss(client, monkeypatch)
    farmer = A.app.test_client(); _login(farmer, "f2@x.co")
    boss.post("/admin/plan/grant", data={"email": "f2@x.co", "days": "30"}, headers=H)     # no section = all, as before
    i = _info("f2@x.co")
    assert all(v["pro"] for v in i["sec"].values()) and i["sec"]["goat"]["all"]


def test_free_batch_limit_counts_each_section_separately(client):
    c = client; _login(c, "f3@x.co")
    _open_batches(c, "broiler", pl.FREE["poultry_batches"])
    _open_batches(c, "duck", 1)                      # chicken is full, duck still has room
    cn = A.get_db(); n_duck = cn.execute("SELECT COUNT(*) FROM poultry_batches WHERE kind='duck'").fetchone()[0]
    n_all = cn.execute("SELECT COUNT(*) FROM poultry_batches").fetchone()[0]; cn.close()
    assert n_duck == 1 and n_all == pl.FREE["poultry_batches"] + 1
    _open_batches(c, "layer", 1)                     # layer is a chicken kind: refused
    cn = A.get_db(); n_all2 = cn.execute("SELECT COUNT(*) FROM poultry_batches").fetchone()[0]; cn.close()
    assert n_all2 == n_all


def test_pro_in_the_duck_section_lifts_only_the_duck_limit(client, monkeypatch):
    boss = _boss(client, monkeypatch)
    farmer = A.app.test_client(); _login(farmer, "f4@x.co")
    _grant(boss, "f4@x.co", "duck")
    _open_batches(farmer, "duck", pl.FREE["poultry_batches"] + 1)
    _open_batches(farmer, "broiler", pl.FREE["poultry_batches"] + 1)
    cn = A.get_db()
    d = cn.execute("SELECT COUNT(*) FROM poultry_batches WHERE kind='duck'").fetchone()[0]
    b = cn.execute("SELECT COUNT(*) FROM poultry_batches WHERE kind='broiler'").fetchone()[0]; cn.close()
    assert d == pl.FREE["poultry_batches"] + 1 and b == pl.FREE["poultry_batches"]


def test_a_request_names_its_section_and_only_that_grant_closes_it(client, monkeypatch):
    boss = _boss(client, monkeypatch)
    farmer = A.app.test_client(); _login(farmer, "f5@x.co")
    farmer.post("/plans/request", data={"section": "cattle", "note": "two cows"}, headers=H)
    farmer.post("/plans/request", data={"section": "goat"}, headers=H)
    farmer.post("/plans/request", data={"section": "goat"}, headers=H)                    # same section twice: one request only
    cn = A.get_db(); rows = cn.execute("SELECT section FROM plan_requests WHERE status='open' ORDER BY id").fetchall(); cn.close()
    assert [r["section"] for r in rows] == ["cattle", "goat"]
    assert "Cattle" in boss.get("/admin").get_data(as_text=True)
    _grant(boss, "f5@x.co", "cattle")
    cn = A.get_db(); rows = cn.execute("SELECT section FROM plan_requests WHERE status='open'").fetchall(); cn.close()
    assert [r["section"] for r in rows] == ["goat"]                                       # goat is still waiting
    assert "Pro" in farmer.get("/plans").get_data(as_text=True)


def test_revoke_one_section_or_everything(client, monkeypatch):
    boss = _boss(client, monkeypatch)
    farmer = A.app.test_client(); _login(farmer, "f6@x.co")
    _grant(boss, "f6@x.co", "duck"); _grant(boss, "f6@x.co", "goat")
    boss.post("/admin/plan/revoke", data={"email": "f6@x.co", "section": "duck"}, headers=H)
    i = _info("f6@x.co"); assert not i["sec"]["duck"]["pro"] and i["sec"]["goat"]["pro"]
    boss.post("/admin/plan/revoke", data={"email": "f6@x.co"}, headers=H)                 # no section = everything, as before
    i = _info("f6@x.co"); assert not i["pro"]


def test_only_the_owner_can_grant_and_bad_sections_are_refused(client, monkeypatch):
    boss = _boss(client, monkeypatch)
    farmer = A.app.test_client(); _login(farmer, "f7@x.co")
    assert farmer.post("/admin/plan/grant", data={"email": "f7@x.co", "section": "duck", "days": "30"}, headers=H).status_code == 404
    _grant(boss, "f7@x.co", "fish")
    assert not _info("f7@x.co")["pro"]
    farmer.post("/plans/request", data={"section": "<script>"}, headers=H)               # unknown section is stored as "not chosen"
    cn = A.get_db(); r = cn.execute("SELECT section FROM plan_requests").fetchone(); cn.close()
    assert r["section"] == ""


def test_payment_note_goes_with_its_section(client):
    import os
    os.environ["PRO_PAY_INFO"] = "bKash 01XXXXXXXXX"
    try:
        c = client; _login(c, "f8@x.co")
        c.post("/plans/payment", data={"section": "chicken", "method": "bkash", "ref": "AB12CD34EF"}, headers=H)
        cn = A.get_db(); r = cn.execute("SELECT section, pay_ref FROM plan_requests").fetchone(); cn.close()
        assert r["section"] == "chicken" and r["pay_ref"] == "AB12CD34EF"
    finally:
        os.environ.pop("PRO_PAY_INFO", None)


def test_plans_page_has_a_card_for_every_section_and_balanced_markup(client):
    c = client; _login(c, "f9@x.co")
    h = c.get("/plans").get_data(as_text=True)
    for name in ("Crop farm", "Chicken farm", "Duck farm", "Cattle farm", "Goat farm"):
        assert name in h
    assert h.count("I want Pro for this section") == 5 and h.count("<div") == h.count("</div>")


def test_my_data_download_and_delete_include_section_plans(client, monkeypatch):
    boss = _boss(client, monkeypatch)
    farmer = A.app.test_client(); _login(farmer, "f10@x.co")
    _grant(boss, "f10@x.co", "goat")
    cn = A.get_db(); uid = cn.execute("SELECT id FROM users WHERE email='f10@x.co'").fetchone()["id"]
    A.delete_user_data(cn, uid); cn.commit()
    left = cn.execute("SELECT COUNT(*) FROM section_plans WHERE user_id=?", (uid,)).fetchone()[0]; cn.close()
    assert left == 0


def test_new_farm_batch_group_buttons_on_see_your_farm(client):
    c = client; _login(c, "f11@x.co")
    c.post("/farm/setup", data={"sections": ["crop", "duck", "goat"]}, headers=H)
    h = c.get("/farm").get_data(as_text=True)
    assert "New farm" in h and "New batch" in h and "New group" in h
    r = c.get("/section/duck?new=1"); assert r.status_code == 302 and r.headers["Location"].endswith("/poultry#new")
    r = c.get("/section/crop?new=1"); assert r.headers["Location"].endswith("/farms#new")
    r = c.get("/section/goat?new=1"); assert r.headers["Location"].endswith("/livestock#new")
    assert 'id="new"' in c.get("/poultry").get_data(as_text=True)
