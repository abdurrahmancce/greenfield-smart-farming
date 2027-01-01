"""v81: the disease history no longer downloads every picture on each visit (saves the free database plan's download allowance)."""
import base64
import os

from conftest import A
from test_v62 import _user, _uid


def _jpeg(seed, size=6000):
    raw = b"\xff\xd8\xff" + bytes((seed * 31 + i * 7) % 256 for i in range(size)) + b"\xff\xd9"
    return raw, "data:image/jpeg;base64," + base64.b64encode(raw).decode()


def _scan(uid, thumb, key=""):
    cn = A.get_db()
    cn.execute("INSERT INTO disease_scans (user_id,farm_id,crop,diagnosis,health_status,confidence,severity,result_json,thumb,lang,photo_key) "
               "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (uid, 0, "rice", "Blast", "diseased", 70, "low", "{}", thumb, "en", key))
    cn.commit(); cn.close()


def _count(uid):
    cn = A.get_db(); n = cn.execute("SELECT COUNT(*) FROM disease_scans WHERE user_id=?", (uid,)).fetchone()[0]; cn.close(); return n


def test_list_has_no_pictures_inside(client):
    c = _user("h1@x.co"); uid = _uid("h1@x.co")
    for i in range(5):
        _scan(uid, _jpeg(i)[1])
    r = c.get("/api/disease-history")
    assert r.status_code == 200 and len(r.data) < 3000                     # five 8 KB pictures would be 40 KB
    j = r.get_json()
    assert len(j) == 5 and all("thumb" not in x and x["thumb_url"].startswith("/api/disease-history/") for x in j)


def test_picture_is_served_once_then_kept_by_the_browser(client):
    c = _user("h2@x.co"); uid = _uid("h2@x.co")
    raw, t = _jpeg(3); _scan(uid, t)
    j = c.get("/api/disease-history").get_json()
    r = c.get(j[0]["thumb_url"])
    assert r.status_code == 200 and r.mimetype == "image/jpeg" and r.data == raw
    assert "max-age" in r.headers["Cache-Control"] and "private" in r.headers["Cache-Control"]
    r2 = c.get(j[0]["thumb_url"], headers={"If-None-Match": r.headers["ETag"]})
    assert r2.status_code == 304 and len(r2.data) == 0


def test_picture_of_another_person_is_not_served(client):
    _user("h3@x.co"); uid = _uid("h3@x.co"); _scan(uid, _jpeg(4)[1])
    sid = A.get_db().execute("SELECT id FROM disease_scans WHERE user_id=?", (uid,)).fetchone()["id"]
    o = _user("h4@x.co")
    assert o.get("/api/disease-history/%d/thumb" % sid).status_code == 404
    assert A.app.test_client().get("/api/disease-history/%d/thumb" % sid).status_code in (302, 401)


def test_scan_without_picture_or_with_bad_data(client):
    c = _user("h5@x.co"); uid = _uid("h5@x.co")
    _scan(uid, ""); _scan(uid, "data:image/jpeg;base64,@@@not-base64@@@")
    j = c.get("/api/disease-history").get_json()
    assert len(j) == 2
    bad = [x for x in j if x["thumb_url"]][0]
    assert c.get(bad["thumb_url"]).status_code == 404
    assert [x for x in j if not x["thumb_url"]]


def test_duplicates_are_still_tidied_once_per_sign_in(client):
    c = _user("h6@x.co"); uid = _uid("h6@x.co")
    same = _jpeg(5)[1]
    _scan(uid, same); _scan(uid, same)                                      # the same photo twice
    _scan(uid, _jpeg(6)[1])                                                 # a different photo: kept
    _scan(uid, "", "k1"); _scan(uid, "", "k1")                              # same photo key twice
    assert _count(uid) == 5
    j = c.get("/api/disease-history").get_json()
    assert _count(uid) == 3 and len(j) == 3
    _scan(uid, same)                                                        # tidy runs once per sign-in, so this stays until the next one
    c.get("/api/disease-history")
    assert _count(uid) == 4


def test_history_page_uses_the_picture_link():
    t = open(os.path.join(os.path.dirname(__file__), "..", "templates", "disease.html"), encoding="utf-8").read()
    assert "h.thumb_url" in t and "th.src=h.thumb;" not in t
