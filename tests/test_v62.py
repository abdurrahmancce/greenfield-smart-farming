"""v62: the financial statement - a Pro feature that adds up crop and poultry money entries over a period."""
import csv
import io
from datetime import date, timedelta

import statement as st
from conftest import A, H


def _user(email, name="Rahim"):
    c = A.app.test_client()
    c.post("/register", data={"name": name, "email": email, "password": "Gf-test-pw-91", "confirm": "Gf-test-pw-91"}, headers=H)
    return c


def _uid(email):
    cn = A.get_db(); r = cn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]; cn.close(); return r


def _seed(email):
    uid = _uid(email); today = date.today().isoformat(); old = (date.today() - timedelta(days=500)).isoformat()
    cn = A.get_db()
    cn.execute("INSERT INTO farms (user_id,farm_name,crop_type,area,location,planting_date) VALUES (?,?,?,?,?,?)", (uid, "North plot", "rice", 2.0, "Chittagong", today))
    fid = cn.execute("SELECT id FROM farms WHERE user_id=?", (uid,)).fetchone()["id"]
    cn.execute("INSERT INTO expense_log (farm_id,user_id,type,category,amount,description,date) VALUES (?,?,?,?,?,?,?)", (fid, uid, "expense", "Seeds", 1000, "", today))
    cn.execute("INSERT INTO expense_log (farm_id,user_id,type,category,amount,description,date) VALUES (?,?,?,?,?,?,?)", (fid, uid, "income", "Crop sale", 5000, "", today))
    cn.execute("INSERT INTO expense_log (farm_id,user_id,type,category,amount,description,date) VALUES (?,?,?,?,?,?,?)", (fid, uid, "expense", "Seeds", 777, "too old", old))
    cn.execute("INSERT INTO poultry_batches (user_id,name,kind,start_date,initial_count,chick_cost) VALUES (?,?,?,?,?,?)", (uid, "Murgi", "broiler", today, 100, 10))
    bid = cn.execute("SELECT id FROM poultry_batches WHERE user_id=?", (uid,)).fetchone()["id"]
    cn.execute("INSERT INTO poultry_money (user_id,batch_id,rec_date,type,category,amount) VALUES (?,?,?,?,?,?)", (uid, bid, today, "expense", "feed", 2000))
    cn.execute("INSERT INTO poultry_money (user_id,batch_id,rec_date,type,category,qty,amount) VALUES (?,?,?,?,?,?,?)", (uid, bid, today, "income", "birds", 50, 4000))
    cn.execute("INSERT INTO poultry_health (user_id,batch_id,rec_date,kind,name,cost) VALUES (?,?,?,?,?,?)", (uid, bid, today, "vaccine", "ND", 300))
    cn.commit(); cn.close()


def _pro(monkeypatch, email="boss@x.co"):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {email})


def test_free_user_sees_a_description_and_no_numbers(client):
    c = _user("free@x.co"); _seed("free@x.co")
    pg = c.get("/statement")
    assert pg.status_code == 200 and b"part of Pro" in pg.data and b"North plot" not in pg.data and b"5,000" not in pg.data
    for url in ("/statement/print", "/statement/export.csv"):
        r = c.get(url)
        assert r.status_code == 302 and "/statement" in r.headers["Location"]                 # no data, no file


def test_pro_totals_add_crop_and_poultry_and_skip_entries_outside_the_period(client, monkeypatch):
    _pro(monkeypatch); c = _user("boss@x.co"); _seed("boss@x.co")
    s = st.summarize(st.collect(A.get_db(), _uid("boss@x.co"), date.today() - timedelta(days=364), date.today()), date.today() - timedelta(days=364), date.today(), farm_areas={"North plot": 2.0})
    assert s["income"] == 5000 + 4000
    assert s["expense"] == 1000 + 2000 + 300 + 100 * 10                                    # seeds + feed + vaccine + chicks bought
    assert s["net"] == s["income"] - s["expense"] == 9000 - 4300
    assert s["crop"] == {"income": 5000.0, "expense": 1000.0} and s["poultry"] == {"income": 4000.0, "expense": 3300.0}
    assert 777 not in [e["amount"] for e in st.collect(A.get_db(), _uid("boss@x.co"), date.today() - timedelta(days=364), date.today())]
    assert len(s["months"]) in (12, 13) and sum(m["income"] for m in s["months"]) == 9000
    f = s["farms"][0]; assert f["name"] == "North plot" and f["area"] == 2.0 and f["per_acre"] == round(4000 / 2)
    assert s["batches"][0]["name"] == "Murgi" and s["batches"][0]["net"] == 4000 - 3300


def test_pages_render_for_pro_in_both_languages_and_csv_matches(client, monkeypatch):
    _pro(monkeypatch); c = _user("boss@x.co"); _seed("boss@x.co")
    en = c.get("/statement").data.decode()
    assert "North plot" in en and "9,000" in en and "4,700" in en and "Printable statement" in en and en.count("<div") == en.count("</div>")
    pr = c.get("/statement/print").data.decode()
    assert "not been audited" in pr and "not a bank statement" in pr and "Murgi" in pr
    r = c.get("/statement/export.csv")
    assert r.status_code == 200 and "text/csv" in r.headers["Content-Type"] and "no-store" in r.headers["Cache-Control"]
    rows = list(csv.reader(io.StringIO(r.data.decode("utf-8-sig"))))
    assert rows[0][0] == "Date" and sum(float(x[5]) for x in rows[1:] if x[1] != "Summary" and x[2] == "income") == 9000
    assert [x for x in rows if x[3] == "Net (income minus expenses)"][0][5] == "4700.0"


def test_csv_cannot_carry_spreadsheet_formulas(client, monkeypatch):
    _pro(monkeypatch); c = _user("boss@x.co"); _seed("boss@x.co")
    cn = A.get_db(); cn.execute("UPDATE farms SET farm_name='=HYPERLINK(\"http://evil\")' WHERE user_id=?", (_uid("boss@x.co"),)); cn.commit(); cn.close()
    body = c.get("/statement/export.csv").data.decode("utf-8-sig")
    assert ',=HYPERLINK' not in body and "'=HYPERLINK" in body


def test_people_only_ever_see_their_own_money(client, monkeypatch):
    _pro(monkeypatch); boss = _user("boss@x.co", "Boss"); _seed("boss@x.co")
    other = _user("other@x.co"); cn = A.get_db(); cn.execute("UPDATE users SET plan='pro', plan_until='' WHERE email='other@x.co'"); cn.commit(); cn.close()
    pg = other.get("/statement").data.decode()
    assert "North plot" not in pg and "Murgi" not in pg and "No income or expense entries" in pg
    assert b"North plot" not in other.get("/statement/export.csv").data


def test_period_choices_are_validated():
    today = date(2026, 12, 20)
    assert st.period("12m", "", "", today)[:2] == (date(2025, 12, 21), today)
    assert st.period("year", "", "", today)[:2] == (date(2026, 1, 1), today)
    assert st.period("lastyear", "", "", today)[:2] == (date(2025, 1, 1), date(2025, 12, 31))
    assert st.period("custom", "2026-03-01", "2026-04-30", today)[:2] == (date(2026, 3, 1), date(2026, 4, 30))
    assert st.period("custom", "2026-05-01", "2026-04-01", today)[2] == "12m"                   # reversed -> default
    assert st.period("custom", "2010-01-01", "2026-04-01", today)[2] == "12m"                   # longer than five years
    assert st.period("custom", "not-a-date", "x", today)[2] == "12m"
    assert st.period("custom", "2026-03-01", "2030-01-01", today)[1] == today                   # never beyond today
    assert st.period("; DROP TABLE users", "", "", today)[2] == "12m"


def test_statement_is_listed_in_navigation_and_plans(client, monkeypatch):
    c = _user("free2@x.co")
    assert 'href="/statement"' in c.get("/dashboard").data.decode()
    assert "Financial statement" in c.get("/plans").data.decode()


def test_heavy_downloads_are_rate_limited(client, monkeypatch):
    monkeypatch.setattr(A, "_throttle_hits", {}); _pro(monkeypatch); c = _user("boss@x.co"); _seed("boss@x.co")
    codes = [c.get("/statement/export.csv").status_code for _ in range(43)]
    assert codes[:40] == [200] * 40 and 302 in codes[40:]
