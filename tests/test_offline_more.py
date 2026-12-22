"""Offline v49: notes and growth records join the offline queue; the service worker keeps old copies for offline use."""
import re
from conftest import A, H
from test_offline_sync import _user, _count

ROOT = __import__("os").path.dirname(__import__("os").path.dirname(__file__))
def _read(p): return open(__import__("os").path.join(ROOT, p), encoding="utf-8").read()


def test_note_and_growth_sync_and_dedupe(client):
    c, fid = _user("n@x.co")
    e = [{"cid": "note1234-1", "kind": "note", "f": {"farm_id": str(fid), "title": "Leaf curl", "note": "north side", "category": "General"}},
         {"cid": "grow1234-1", "kind": "growth", "f": {"farm_id": str(fid), "planting_date": "2026-12-01", "expected_days": "100", "growth_stage": "Seedling"}}]
    r = c.post("/api/offline/sync", json={"entries": e}, headers=H).get_json()
    assert sorted(r["done"]) == ["grow1234-1", "note1234-1"] and not r["rejected"]
    c.post("/api/offline/sync", json={"entries": e}, headers=H)                       # retry: still one row each
    assert _count("crop_notes") == 1 and _count("crop_growth") == 1
    cn = A.get_db(); g = cn.execute("SELECT harvest_date FROM crop_growth").fetchone(); cn.close()
    assert g["harvest_date"] == "2027-03-11"                                         # 2026-12-01 + 100 days


def test_note_and_growth_validation_and_ownership(client):
    a, fid = _user("a2@x.co"); b, _ = _user("b2@x.co")
    r = b.post("/api/offline/sync", json={"entries": [
        {"cid": "bnote123-1", "kind": "note", "f": {"farm_id": str(fid), "note": "x"}},                 # Alice's farm
        {"cid": "bnote123-2", "kind": "note", "f": {"farm_id": "1", "note": "   "}},                    # empty text
        {"cid": "bgrow123-1", "kind": "growth", "f": {"farm_id": str(fid), "planting_date": "2026-12-01"}},
        {"cid": "bgrow123-2", "kind": "growth", "f": {"farm_id": "1", "planting_date": "not-a-date"}}]}, headers=H).get_json()
    assert r["done"] == [] and len(r["rejected"]) == 4
    assert _count("crop_notes") == 0 and _count("crop_growth") == 0


def test_note_and_growth_forms_still_work_online(client):
    c, fid = _user("o2@x.co")
    r = c.post("/notes/add", data={"farm_id": fid, "title": "T", "note": "body", "category": "General"}, headers={**H, "X-GF-Fetch": "1"})
    assert r.status_code == 200 and r.get_json()["ok"] and _count("crop_notes") == 1
    r = c.post("/notes/add", data={"farm_id": fid, "note": ""}, headers={**H, "X-GF-Fetch": "1"})
    assert r.status_code == 400
    r = c.post("/growth/add", data={"farm_id": fid, "planting_date": "2026-12-01"}, headers=H)          # normal form post
    assert r.status_code == 302 and _count("crop_growth") == 1
    r = c.post("/growth/add", data={"farm_id": fid, "planting_date": "2026-12-01"}, headers={**H, "X-GF-Fetch": "1"})
    assert r.status_code == 200 and r.get_json()["ok"]


def test_service_worker_keeps_old_copies_and_warms_only_known_pages():
    sw, warm = _read("static/sw.js"), _read("static/js/offline-warm.js")
    assert int(re.search(r"const VERSION = 'v(\d+)'", sw).group(1)) >= 13 and "MAX_OFFLINE_MS" in sw
    assert "pages.delete(req); saved = undefined; }\n  }" not in sw                  # the 12 h delete is gone
    assert "/set-language/" in sw                                                    # language change wipes the saved pages
    sw_list = set(re.findall(r"'(/[a-z]+)'", sw[sw.index("const WARM_OK"):sw.index("];", sw.index("const WARM_OK"))]))
    js_list = set(re.findall(r"'(/[a-z]+)'", warm[warm.index("var PAGES"):warm.index("];", warm.index("var PAGES"))]))
    assert js_list and js_list == sw_list
    for private in ("/profile", "/sensors", "/report", "/account", "/admin", "/login"):
        assert private not in sw_list


def test_every_warmed_page_exists_and_pages_are_wired(client):
    c, _ = _user("w@x.co")
    sw = _read("static/sw.js")
    for path in re.findall(r"'(/[a-z]+)'", sw[sw.index("const WARM_OK"):sw.index("];", sw.index("const WARM_OK"))]):
        assert c.get(path).status_code == 200, path
    html = c.get("/dashboard").get_data(as_text=True)
    assert "js/offline-warm.js" in html and "js/offline-sync.js" in html
    assert "/static/js/offline-warm.js" in sw                                        # pre-cached
    assert "Pages saved on this phone" in c.get("/offline").get_data(as_text=True)
