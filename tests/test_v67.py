"""v67: the financial statement also adds up cattle and goat entries."""
import csv
import io
from datetime import date, timedelta

import statement as st
from conftest import A, H
from test_v62 import _user, _uid, _pro


def _seed_livestock(email):
    uid = _uid(email); today = date.today().isoformat(); old = (date.today() - timedelta(days=500)).isoformat()
    cn = A.get_db()
    cn.execute("INSERT INTO livestock_groups (user_id,name,kind,start_date,initial_count,unit_cost) VALUES (?,?,?,?,?,?)", (uid, "Lal gai", "dairy_cow", today, 4, 1000))
    gid = cn.execute("SELECT id FROM livestock_groups WHERE user_id=?", (uid,)).fetchone()["id"]
    cn.execute("INSERT INTO livestock_money (user_id,group_id,rec_date,type,category,amount) VALUES (?,?,?,?,?,?)", (uid, gid, today, "expense", "feed", 500))
    cn.execute("INSERT INTO livestock_money (user_id,group_id,rec_date,type,category,qty,amount) VALUES (?,?,?,?,?,?,?)", (uid, gid, today, "income", "milk", 50, 3500))
    cn.execute("INSERT INTO livestock_money (user_id,group_id,rec_date,type,category,amount) VALUES (?,?,?,?,?,?)", (uid, gid, old, "expense", "feed", 999))
    cn.execute("INSERT INTO livestock_health (user_id,group_id,rec_date,kind,name,cost) VALUES (?,?,?,?,?,?)", (uid, gid, today, "vaccine", "From packet", 200))
    cn.commit(); cn.close()


def _summary(email):
    a, b = date.today() - timedelta(days=364), date.today()
    cn = A.get_db(); entries = st.collect(cn, _uid(email), a, b); cn.close()
    return entries, st.summarize(entries, a, b)


def test_livestock_entries_are_added(client):
    _user("ls1@x.co"); _seed = _seed_livestock("ls1@x.co")
    entries, s = _summary("ls1@x.co")
    assert s["livestock"] == {"income": 3500.0, "expense": 500 + 200 + 4 * 1000}              # feed + vaccine + animals bought
    assert s["income"] == 3500 and s["expense"] == 4700 and s["net"] == -1200
    assert 999 not in [e["amount"] for e in entries]                                             # older than the period
    g = s["groups"][0]; assert g["name"] == "Lal gai" and g["net"] == 3500 - 4700
    assert s["crop"] == {"income": 0.0, "expense": 0.0} and s["poultry"] == {"income": 0.0, "expense": 0.0}


def test_labels_are_the_livestock_ones(client):
    _user("ls2@x.co"); _seed_livestock("ls2@x.co")
    entries, _ = _summary("ls2@x.co")
    labels = {st.cat_label(e, False) for e in entries}
    assert {"Feed & fodder", "Milk sold", "Vaccines, medicine & vet", "Animals bought"} <= labels
    assert "Animals bought" in {st.cat_label(e, False) for e in entries if e["cat_key"] == "lc"}
    assert "কেনা পশু" in {st.cat_label(e, True) for e in entries}


def test_pro_pages_show_livestock_and_csv_names_the_source(client, monkeypatch):
    _pro(monkeypatch); c = _user("boss@x.co"); _seed_livestock("boss@x.co")
    en = c.get("/statement").get_data(as_text=True)
    assert "Lal gai" in en and "Cattle &amp; goats" in en and "By cattle &amp; goat group" in en and en.count("<div") == en.count("</div>")
    assert "Lal gai" in c.get("/statement/print").get_data(as_text=True)
    rows = list(csv.reader(io.StringIO(c.get("/statement/export.csv").get_data(as_text=True))))
    assert any(r[1] == "Cattle & goats" for r in rows[1:]) and rows[0][4] == "Farm / batch / group"
    assert sum(float(r[5]) for r in rows[1:] if r[1] != "Summary" and r[2] == "income") == 3500


def test_other_users_livestock_is_not_counted(client):
    _user("ls3@x.co"); _user("ls4@x.co"); _seed_livestock("ls3@x.co")
    _, s = _summary("ls4@x.co")
    assert s["livestock"] == {"income": 0.0, "expense": 0.0} and s["groups"] == []
