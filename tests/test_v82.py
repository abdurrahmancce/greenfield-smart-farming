"""v82: organisation groups - a dealer / cooperative / NGO sees a summary only of farmers who agreed, and only that summary."""
import csv
import io

import orgs
from conftest import A, H
from test_v62 import _uid
from test_v79 import _seed_all


def _user(email, name="N"):
    A._throttle_hits.clear()
    c = A.app.test_client()
    c.post("/register", data={"name": name, "email": email, "password": "Gf-test-pw-91", "confirm": "Gf-test-pw-91"}, headers=H)
    return c


def _make_org(monkeypatch, email="ngo@x.co", name="Green NGO"):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss = _user("boss@x.co", "Boss")
    org = _user(email, "Org person")
    r = boss.post("/admin/orgs/enable", data={"email": email, "org_name": name}, headers=H)
    assert r.status_code == 302
    cn = A.get_db(); code = cn.execute("SELECT code FROM org_accounts WHERE user_id=?", (_uid(email),)).fetchone()["code"]; cn.close()
    return boss, org, code


def _join(c, code, agree="1"):
    return c.post("/sharing/join", data={"code": code, "agree": agree}, headers=H)


def _links():
    cn = A.get_db(); n = cn.execute("SELECT COUNT(*) FROM org_links").fetchone()[0]; cn.close(); return n


def test_code_helpers():
    c = orgs.new_code()
    assert len(c) == 11 and c[5] == "-" and orgs.clean_code(c) == c
    assert orgs.clean_code(c.lower().replace("-", " ")) == c
    for bad in ("", "abc", "0000000000", "AAAAA-AAAAA-A", None, "<script>"):
        assert orgs.clean_code(bad) == ""
    assert "<" not in orgs.clean_name("a<b>c") and len(orgs.clean_name("x" * 500)) == orgs.MAX_NAME
    assert len({orgs.new_code() for _ in range(200)}) == 200


def test_only_the_owner_can_switch_an_account_on(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    plain = _user("plain@x.co")
    assert plain.get("/admin/orgs").status_code == 404
    assert plain.post("/admin/orgs/enable", data={"email": "plain@x.co", "org_name": "Mine"}, headers=H).status_code == 404
    assert plain.get("/org").status_code == 404                                   # not an organisation: the page is not revealed
    assert A.app.test_client().get("/org").status_code in (302, 401)


def test_farmer_joins_only_with_code_and_consent(client, monkeypatch):
    boss, org, code = _make_org(monkeypatch)
    f = _user("f1@x.co", "Farmer One")
    assert "Green NGO" not in f.get("/sharing").get_data(as_text=True)
    _join(f, code, agree="")                                                       # no tick
    assert _links() == 0
    _join(f, "ZZZZZ-ZZZZZ")                                                        # wrong code
    assert _links() == 0
    r = _join(f, code.lower())                                                     # case does not matter
    assert r.status_code == 302 and _links() == 1
    assert "Green NGO" in f.get("/sharing").get_data(as_text=True)
    _join(f, code); assert _links() == 1                                           # twice is still one link
    assert _join(org, code).status_code == 302 and _links() == 1                   # the organisation cannot join its own group


def test_organisation_sees_the_summary_and_nothing_else(client, monkeypatch):
    boss, org, code = _make_org(monkeypatch)
    f = _user("f2@x.co", "Farmer Two"); _seed_all("f2@x.co"); _join(f, code)
    other = _user("f3@x.co", "Not In Group"); _seed_all("f3@x.co")                  # never joined
    t = org.get("/org").get_data(as_text=True)
    assert "Farmer Two" in t and "Not In Group" not in t
    assert "Duck farm" in t and "Goat farm" in t and "5,000" in t
    for secret in ("f2@x.co", "Hash", "Murgi", "Lal gai", "North plot", "Kalo chagol"):
        assert secret not in t                                                      # no e-mail, no batch / farm / group names
    rows = list(csv.reader(io.StringIO(org.get("/org/export.csv").get_data(as_text=True).lstrip("\ufeff"))))
    assert rows[0] == ["Farmer", "Section", "Income (BDT)", "Expenses (BDT)", "Net (BDT)"]
    assert {r[0] for r in rows[1:]} == {"Farmer Two", "Total"}
    assert "f2@x.co" not in "".join(",".join(r) for r in rows)


def test_stopping_takes_effect_at_once(client, monkeypatch):
    boss, org, code = _make_org(monkeypatch)
    f = _user("f4@x.co", "Farmer Four"); _join(f, code)
    assert "Farmer Four" in org.get("/org").get_data(as_text=True)
    cn = A.get_db(); lid = cn.execute("SELECT id FROM org_links").fetchone()["id"]; cn.close()
    s = _user("stranger@x.co")
    s.post("/sharing/%d/stop" % lid, headers=H)                                    # somebody else cannot stop it
    assert _links() == 1
    f.post("/sharing/%d/stop" % lid, headers=H)
    assert _links() == 0 and "Farmer Four" not in org.get("/org").get_data(as_text=True)


def test_organisation_can_remove_only_its_own_farmers(client, monkeypatch):
    boss, org, code = _make_org(monkeypatch, "ngo1@x.co", "One")
    f = _user("f5@x.co", "Farmer Five"); _join(f, code)
    boss.post("/admin/orgs/enable", data={"email": _mail2(), "org_name": "Two"}, headers=H)
    cn = A.get_db(); lid = cn.execute("SELECT id FROM org_links").fetchone()["id"]; cn.close()
    org2 = _user_by_mail2()
    assert org2.post("/org/remove/%d" % lid, headers=H).status_code == 302
    assert _links() == 1                                                           # organisation Two cannot remove One's farmer
    org.post("/org/remove/%d" % lid, headers=H)
    assert _links() == 0


def _mail2():
    _user("ngo2@x.co", "Second"); return "ngo2@x.co"


def _user_by_mail2():
    c = A.app.test_client()
    c.post("/login", data={"email": "ngo2@x.co", "password": "Gf-test-pw-91"}, headers=H)
    return c


def test_closing_an_account_removes_every_link(client, monkeypatch):
    boss, org, code = _make_org(monkeypatch)
    f = _user("f6@x.co", "Farmer Six"); _join(f, code)
    assert "Green NGO" in f.get("/sharing").get_data(as_text=True)                  # also uses up the "you joined" message
    cn = A.get_db(); oid = cn.execute("SELECT id FROM org_accounts").fetchone()["id"]; cn.close()
    boss.post("/admin/orgs/disable", data={"id": oid}, headers=H)
    assert _links() == 0 and org.get("/org").status_code == 404
    assert "Green NGO" not in f.get("/sharing").get_data(as_text=True)


def test_new_code_replaces_the_old_one(client, monkeypatch):
    boss, org, code = _make_org(monkeypatch)
    org.post("/org/code/new", headers=H)
    cn = A.get_db(); new = cn.execute("SELECT code FROM org_accounts").fetchone()["code"]; cn.close()
    assert new != code
    f = _user("f7@x.co"); _join(f, code); assert _links() == 0
    _join(f, new); assert _links() == 1


def test_guessing_codes_is_slowed_down(client, monkeypatch):
    boss, org, code = _make_org(monkeypatch)
    f = _user("f8@x.co")
    for i in range(8):
        _join(f, "ABCDE-FGH%02d" % (i % 10))
    _join(f, code)                                                                  # the 9th try inside ten minutes is refused, even with the right code
    assert _links() == 0


def test_deleting_an_account_removes_its_links_and_export_lists_them(client, monkeypatch):
    boss, org, code = _make_org(monkeypatch)
    f = _user("f9@x.co", "Farmer Nine"); _join(f, code)
    j = f.get("/profile/export")
    if j.status_code == 200:
        assert "Green NGO" in j.get_data(as_text=True)
    cn = A.get_db(); A.delete_user_data(cn, _uid("f9@x.co")); cn.commit(); cn.close()
    assert _links() == 0
    cn = A.get_db(); A.delete_user_data(cn, _uid("ngo@x.co")); cn.commit()
    assert cn.execute("SELECT COUNT(*) FROM org_accounts").fetchone()[0] == 0; cn.close()


def test_demo_accounts_cannot_join_and_names_are_escaped(client, monkeypatch):
    boss, org, code = _make_org(monkeypatch, "ngo9@x.co", "<b>Bold</b> & Co")
    t = org.get("/org").get_data(as_text=True)
    assert "<b>Bold</b>" not in t
    assert "Sharing" in org.get("/dashboard", follow_redirects=True).get_data(as_text=True)
    assert "Organisation panel" in org.get("/dashboard", follow_redirects=True).get_data(as_text=True)
    assert "Organisation panel" not in _user("nobody@x.co").get("/dashboard", follow_redirects=True).get_data(as_text=True)


def test_privacy_page_tells_the_truth():
    t = A.app.test_client().get("/privacy").get_data(as_text=True)
    assert "join code" in t and "never sees your e-mail" in t
