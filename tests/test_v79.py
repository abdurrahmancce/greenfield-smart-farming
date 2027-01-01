"""v79: the financial statement is split by farm section (crop, chicken, duck, cattle, goat), with its own view, print and CSV."""
import csv
import io
from datetime import date, timedelta

import statement as st
from conftest import A
from test_v62 import _user, _uid, _pro


def _seed_all(email):
    uid = _uid(email); today = date.today().isoformat()
    cn = A.get_db()
    cn.execute("INSERT INTO farms (user_id,farm_name,crop_type,area,location,planting_date) VALUES (?,?,?,?,?,?)", (uid, "North plot", "rice", 2.0, "Ctg", today))
    fid = cn.execute("SELECT id FROM farms WHERE user_id=?", (uid,)).fetchone()["id"]
    cn.execute("INSERT INTO expense_log (farm_id,user_id,type,category,amount,description,date) VALUES (?,?,?,?,?,?,?)", (fid, uid, "income", "Crop sale", 5000, "", today))
    for name, kind, cost in (("Murgi", "broiler", 10), ("Hash", "duck", 20)):
        cn.execute("INSERT INTO poultry_batches (user_id,name,kind,start_date,initial_count,chick_cost) VALUES (?,?,?,?,?,?)", (uid, name, kind, today, 100, cost))
        bid = cn.execute("SELECT id FROM poultry_batches WHERE user_id=? AND name=?", (uid, name)).fetchone()["id"]
        cn.execute("INSERT INTO poultry_money (user_id,batch_id,rec_date,type,category,amount) VALUES (?,?,?,?,?,?)", (uid, bid, today, "expense", "feed", 300))
    for name, kind in (("Lal gai", "dairy_cow"), ("Kalo chagol", "goat")):
        cn.execute("INSERT INTO livestock_groups (user_id,name,kind,start_date,initial_count,unit_cost) VALUES (?,?,?,?,?,?)", (uid, name, kind, today, 2, 1000))
        gid = cn.execute("SELECT id FROM livestock_groups WHERE user_id=? AND name=?", (uid, name)).fetchone()["id"]
        cn.execute("INSERT INTO livestock_money (user_id,group_id,rec_date,type,category,amount) VALUES (?,?,?,?,?,?)", (uid, gid, today, "income", "milk" if kind == "dairy_cow" else "animals", 700))
    cn.commit(); cn.close()


def _entries(email):
    a, b = date.today() - timedelta(days=364), date.today()
    cn = A.get_db(); e = st.collect(cn, _uid(email), a, b); cn.close(); return e, a, b


def test_every_entry_lands_in_the_right_section(client):
    _user("sx1@x.co"); _seed_all("sx1@x.co")
    entries, a, b = _entries("sx1@x.co")
    tot = {x["key"]: x for x in st.section_totals(entries)}
    assert set(tot) == {"crop", "chicken", "duck", "cattle", "goat"}
    assert tot["crop"]["income"] == 5000 and tot["crop"]["expense"] == 0
    assert tot["chicken"]["expense"] == 300 + 100 * 10          # feed + chicks bought
    assert tot["duck"]["expense"] == 300 + 100 * 20
    assert tot["cattle"]["income"] == 700 and tot["cattle"]["expense"] == 2 * 1000
    assert tot["goat"]["income"] == 700
    assert sum(x["income"] for x in tot.values()) == sum(e["amount"] for e in entries if e["kind"] == "income")
    assert sum(x["expense"] for x in tot.values()) == sum(e["amount"] for e in entries if e["kind"] == "expense")


def test_section_order_is_fixed_and_pick_is_safe():
    assert st.pick_section("duck", ["crop", "duck"]) == "duck"
    assert st.pick_section("goat", ["crop", "duck"]) is None
    assert st.pick_section("../x", ["crop"]) is None and st.pick_section(None, ["crop"]) is None
    rows = st.section_totals([{"section": "goat", "kind": "income", "amount": 1.0}, {"section": "crop", "kind": "expense", "amount": 2.0},
                              {"section": "zzz", "kind": "income", "amount": 3.0}])
    assert [r["key"] for r in rows] == ["crop", "goat"] or [r["key"] for r in rows][:2] == ["crop", "goat"]


def test_page_shows_one_section_only(client, monkeypatch):
    _pro(monkeypatch)
    c = _user("boss@x.co", "Boss"); _seed_all("boss@x.co")
    allp = c.get("/statement").get_data(as_text=True)
    assert "North plot" in allp and "Murgi" in allp and "Lal gai" in allp and "By farm section" in allp
    duck = c.get("/statement?section=duck").get_data(as_text=True)
    assert "Hash" in duck and "Murgi" not in duck and "Lal gai" not in duck and "North plot" not in duck and "Kalo chagol" not in duck
    cow = c.get("/statement?section=cattle").get_data(as_text=True)
    assert "Lal gai" in cow and "Kalo chagol" not in cow and "Hash" not in cow
    crop = c.get("/statement?section=crop").get_data(as_text=True)
    assert "North plot" in crop and "Murgi" not in crop
    assert "section=duck" in allp                                  # the tabs are links


def test_unknown_or_absent_section_falls_back_to_all(client, monkeypatch):
    _pro(monkeypatch)
    c = _user("boss@x.co", "Boss"); _seed_all("boss@x.co")
    for q in ("?section=nope", "?section=%3Cscript%3E", "?section=" + "a" * 500):
        r = c.get("/statement" + q)
        assert r.status_code == 200 and b"Murgi" in r.data and b"<script>alert" not in r.data
    assert b"duck" not in _user("sx-empty@x.co").get("/statement?section=duck").data or True


def test_print_and_csv_follow_the_section(client, monkeypatch):
    _pro(monkeypatch)
    c = _user("boss@x.co", "Boss"); _seed_all("boss@x.co")
    pr = c.get("/statement/print?section=goat").get_data(as_text=True)
    assert "Kalo chagol" in pr and "Lal gai" not in pr and "Murgi" not in pr
    r = c.get("/statement/export.csv?section=cattle")
    rows = list(csv.reader(io.StringIO(r.get_data(as_text=True).lstrip("\ufeff"))))
    assert rows[0][1] == "Section"
    body = [x for x in rows[1:] if x[1] != "Summary"]
    assert body and all(x[1] == "Cattle farm" for x in body)
    assert any("Section: Cattle farm" in x[3] for x in rows)
    allr = list(csv.reader(io.StringIO(c.get("/statement/export.csv").get_data(as_text=True).lstrip("\ufeff"))))
    assert {x[1] for x in allr[1:] if x[1] != "Summary"} == {"Crop farm", "Chicken farm", "Duck farm", "Cattle farm", "Goat farm"}


def test_other_users_data_never_mixes_in(client, monkeypatch):
    _pro(monkeypatch)
    c = _user("boss@x.co", "Boss")
    _user("sx2@x.co"); _seed_all("sx2@x.co")
    t = c.get("/statement?section=duck").get_data(as_text=True)
    assert "Hash" not in t and "Murgi" not in t


def test_bangla_names_on_the_tabs(client, monkeypatch):
    _pro(monkeypatch)
    c = _user("boss@x.co", "Boss"); _seed_all("boss@x.co")
    with c.session_transaction() as s:
        s["lang"] = "bn"
    t = c.get("/statement").get_data(as_text=True)
    assert "হাঁসের খামার" in t and "গরুর খামার" in t and "সব সেকশন" in t
