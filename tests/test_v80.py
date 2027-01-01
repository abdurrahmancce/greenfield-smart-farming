"""v80: every farm section's own dashboard has a small income/expense card (this month, last 30 days, this year)."""
from datetime import date, timedelta

import realdata
import statement as st
from conftest import A
from test_v62 import _user, _uid
from test_v79 import _seed_all


def _card(email, section):
    cn = A.get_db(); r = st.card_data(cn, _uid(email), section, realdata.bd_today()); cn.close(); return r


def test_card_adds_up_only_its_section(client):
    _user("mc1@x.co"); _seed_all("mc1@x.co")
    duck = _card("mc1@x.co", "duck")
    y = {p["key"]: p for p in duck["spans"]}["year"]
    assert y["expense"] == 300 + 100 * 20 and y["income"] == 0 and y["net"] == -(300 + 2000)
    cow = {p["key"]: p for p in _card("mc1@x.co", "cattle")["spans"]}["year"]
    assert cow["income"] == 700 and cow["expense"] == 2000
    assert _card("mc1@x.co", "crop")["top_expenses"] == []
    assert duck["top_expenses"][0]["amount"] == 2000


def test_card_matches_the_statement(client):
    _user("mc2@x.co"); _seed_all("mc2@x.co")
    today = realdata.bd_today()
    cn = A.get_db(); entries = st.collect(cn, _uid("mc2@x.co"), date(today.year, 1, 1), today); cn.close()
    want = {x["key"]: x for x in st.section_totals(entries)}
    for sec in ("crop", "chicken", "duck", "cattle", "goat"):
        got = {p["key"]: p for p in _card("mc2@x.co", sec)["spans"]}["year"]
        assert got["income"] == want[sec]["income"] and got["expense"] == want[sec]["expense"]


def test_no_entries_means_no_card(client):
    _user("mc3@x.co")
    assert _card("mc3@x.co", "duck") is None


def test_old_entries_fall_out_of_the_short_spans(client):
    c = _user("mc4@x.co"); uid = _uid("mc4@x.co")
    today = realdata.bd_today(); old = today - timedelta(days=60)
    if old.year != today.year:
        return                                   # early January: the year view would not contain a 60-day-old entry
    cn = A.get_db()
    cn.execute("INSERT INTO farms (user_id,farm_name,crop_type,area,location,planting_date) VALUES (?,?,?,?,?,?)", (uid, "F", "rice", 1, "x", today.isoformat()))
    fid = cn.execute("SELECT id FROM farms WHERE user_id=?", (uid,)).fetchone()["id"]
    cn.execute("INSERT INTO expense_log (farm_id,user_id,type,category,amount,description,date) VALUES (?,?,?,?,?,?,?)", (fid, uid, "expense", "Seeds", 900, "", old.isoformat()))
    cn.commit(); cn.close()
    sp = {p["key"]: p for p in _card("mc4@x.co", "crop")["spans"]}
    assert sp["year"]["expense"] == 900 and sp["last30"]["expense"] == 0 and sp["month"]["expense"] == 0


def test_pages_show_the_card_and_only_the_own_one(client):
    c = _user("mc5@x.co"); _seed_all("mc5@x.co")
    A.app.test_client()
    crop = c.get("/dashboard", follow_redirects=True).get_data(as_text=True)          # before visiting another section
    assert "Income and expenses" in crop and "section=crop" in crop and "Hash" not in crop
    d = c.get("/section/duck/dashboard").get_data(as_text=True)
    assert "Income and expenses" in d and "Hash" in d and "Lal gai" not in d
    assert "section=duck" in d                                    # link to the matching statement tab
    o = _user("mc6@x.co")
    assert "Income and expenses" not in o.get("/dashboard", follow_redirects=True).get_data(as_text=True)
