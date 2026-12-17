"""v55: usage counting - real page opens only, one row per person/day/page, admin sees people not names."""
import app as A
from conftest import H
from test_offline_sync import _user

NAV = {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
BG = {"Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}


def _rows(uid):
    cn = A.get_db()
    r = [(x["feature"], x["day"]) for x in cn.execute("SELECT feature, day FROM usage_daily WHERE user_id=?", (uid,)).fetchall()]
    cn.close()
    return r


def _uid(c):
    with c.session_transaction() as s:
        return s["user_id"]


def test_real_page_open_is_counted_once_per_day(client):
    A._USAGE_SEEN.clear()
    c, _ = _user("u55a@x.co"); uid = _uid(c)
    for _i in range(3):
        assert c.get("/notes", headers=NAV).status_code == 200
    rows = _rows(uid)
    assert [f for f, _ in rows].count("Farm notes") == 1


def test_background_fetch_is_not_counted(client):
    """The offline 'save pages' step downloads pages in the background; that is not someone using the app."""
    A._USAGE_SEEN.clear()
    c, _ = _user("u55b@x.co"); uid = _uid(c)
    c.get("/growth", headers=BG); c.get("/market")           # no Sec-Fetch-Mode at all counts as not-a-navigation too
    assert _rows(uid) == []


def test_demo_account_is_not_counted(client):
    A._USAGE_SEEN.clear()
    c = A.app.test_client()
    c.post("/demo", headers=H)
    uid = _uid(c)
    c.get("/dashboard", headers=NAV)
    assert _rows(uid) == []


def test_account_delete_removes_usage_rows(client):
    A._USAGE_SEEN.clear()
    c, _ = _user("u55c@x.co"); uid = _uid(c)
    c.get("/weather", headers=NAV)
    assert _rows(uid)
    cn = A.get_db(); A.delete_user_data(cn, uid); cn.commit(); cn.close()
    assert _rows(uid) == []


def test_usage_stats_count_people_and_returning(client):
    import datetime as dt
    A._USAGE_SEEN.clear()
    c1, _ = _user("u55d@x.co"); u1 = _uid(c1)
    c2, _ = _user("u55e@x.co"); u2 = _uid(c2)
    today = A.realdata.bd_today()
    cn = A.get_db()
    for uid, back in ((u1, 0), (u1, 2), (u1, 40), (u2, 0)):
        cn.execute("INSERT INTO usage_daily (user_id,day,feature) VALUES (?,?,?)", (uid, (today - dt.timedelta(days=back)).isoformat(), "Dashboard"))
    cn.commit()
    st = A.usage_stats(cn, today); cn.close()
    assert st["dau"] >= 2 and st["wau"] >= 2 and st["returning7"] >= 1
    assert st["mau"] >= 2 and len(st["series"]) == 14 and st["series"][-1]["n"] >= 2
    assert any(p["feature"] == "Dashboard" for p in st["pages"])


def test_admin_page_shows_usage_block_to_admin_only(client, monkeypatch):
    c, _ = _user("u55f@x.co")
    assert c.get("/admin").status_code == 404               # not an admin: the page does not exist
    monkeypatch.setattr(A, "is_admin", lambda u: True)
    html = c.get("/admin").data.decode()
    assert "Who actually uses the app" in html and "Active today" in html and "Came back" in html


def test_rls_helper_is_a_noop_on_sqlite_and_has_no_percent_sign(client):
    import inspect
    cn = A.get_db(); A.enable_rls(cn); cn.close()          # must simply do nothing here
    src = inspect.getsource(A.enable_rls)
    do_line = [l for l in src.splitlines() if "EXECUTE" in l][0]
    assert "%" not in do_line
