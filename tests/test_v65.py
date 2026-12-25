"""v65: Privacy and Terms pages, Pro payment note (one transaction ID, once), saved plans (limits, ownership, Pro compare)."""
import os

import pytest
from conftest import A, H

PW = "Gf-test-pw-91"


def _user(email, name="N"):
    c = A.app.test_client()
    c.post("/register", data={"name": name, "email": email, "password": PW, "confirm": PW}, headers=H)
    return c


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("PRO_PAY_INFO", "bKash personal 01XXXXXXXXX")
    monkeypatch.setattr(A, "_throttle_hits", {})
    monkeypatch.setattr(A, "_run_bg", lambda fn, *a: None)                                       # no mail, no thread


def _make_pro(email):
    conn = A.get_db()
    uid = conn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()["id"]
    conn.execute("UPDATE users SET plan=?, plan_until=? WHERE id=?", ("pro", "2099-01-01", uid))
    conn.commit(); conn.close()


# ── legal pages ──────────────────────────────────────────────────────────────
def test_privacy_and_terms_are_public_and_say_the_real_things(client):
    for path, words in (("/privacy", ("Supabase", "Gemini", "Brevo", "Download my data")), ("/terms", ("Pro", "refund"))):
        r = client.get(path)
        assert r.status_code == 200
        t = r.get_data(as_text=True)
        assert all(w in t for w in words), (path, [w for w in words if w not in t])
        assert "no cloud upload" not in t


def test_register_page_no_longer_claims_data_stays_local(client):
    t = client.get("/register").get_data(as_text=True)
    assert "stays on your local machine" not in t and "/terms" in t and "/privacy" in t


def test_legal_pages_in_bengali(client):
    client.get("/set-language/bn")
    t = client.get("/privacy").get_data(as_text=True)
    assert "গোপনীয়তা" in t


# ── payment note ─────────────────────────────────────────────────────────────
def _pay(c, ref="TX12AB34CD", method="bkash", **kw):
    d = {"method": method, "ref": ref, "amount": "300", "from4": "01234", "note": "hi"}
    d.update(kw)
    return c.post("/plans/payment", data=d, headers=H, follow_redirects=True)


def test_payment_is_stored_and_the_owner_sees_it(client, monkeypatch):
    monkeypatch.setattr(A, "ADMIN_EMAILS", {"boss@x.co"})
    boss = _user("boss@x.co"); f = _user("farmer@x.co", "Rahim")
    _pay(f, ref="tx 12ab 34cd")
    conn = A.get_db(); row = conn.execute("SELECT * FROM plan_requests WHERE pay_ref<>''").fetchone(); conn.close()
    assert row["pay_ref"] == "TX12AB34CD" and row["pay_method"] == "bkash" and row["pay_from4"] == "1234" and row["pay_amount"] == 300
    assert "TX12AB34CD" in boss.get("/admin").get_data(as_text=True)


def test_a_transaction_id_can_be_used_only_once_even_by_someone_else(client):
    a = _user("a@x.co"); b = _user("b@x.co")
    _pay(a, ref="SAME123456")
    r = _pay(b, ref="same123456")
    assert "already submitted" in r.get_data(as_text=True)
    conn = A.get_db(); n = conn.execute("SELECT COUNT(*) FROM plan_requests WHERE pay_ref='SAME123456'").fetchone()[0]; conn.close()
    assert n == 1


def test_payment_input_is_checked(client):
    f = _user("f@x.co")
    for bad in ({"ref": "ab"}, {"ref": "has space!!"}, {"method": "paypal"}, {"amount": "abc"}, {"ref": "X" * 40}):
        _pay(f, **bad)
    conn = A.get_db(); n = conn.execute("SELECT COUNT(*) FROM plan_requests WHERE pay_ref<>''").fetchone()[0]; conn.close()
    assert n == 0


def test_payment_is_throttled_and_blocked_for_demo_and_without_pay_info(client, monkeypatch):
    f = _user("f@x.co")
    for i in range(10):
        _pay(f, ref="REF%07d" % i)
    conn = A.get_db(); n = conn.execute("SELECT COUNT(*) FROM plan_requests WHERE pay_ref<>''").fetchone()[0]; conn.close()
    assert n <= 6
    monkeypatch.delenv("PRO_PAY_INFO")
    g = _user("g@x.co"); _pay(g, ref="ZZZZ123456")
    conn = A.get_db(); n2 = conn.execute("SELECT COUNT(*) FROM plan_requests WHERE pay_ref='ZZZZ123456'").fetchone()[0]; conn.close()
    assert n2 == 0
    assert "bKash personal" not in g.get("/plans").get_data(as_text=True)


def test_plans_page_shows_the_benefits_and_locks_pro_rows_for_free(client):
    f = _user("f@x.co")
    t = f.get("/plans").get_data(as_text=True)
    assert "What your plan gives you" in t and "🔒" in t and "bKash personal" in t
    _make_pro("f@x.co")
    t2 = f.get("/plans").get_data(as_text=True)
    assert "What your plan gives you" in t2 and "🔒" not in t2.split("What your plan gives you", 1)[1].split("</section>")[0][:3000]


# ── saved plans ──────────────────────────────────────────────────────────────
PLAN = {"crop": "boro_rice", "area": "2", "price": "", "yield": ""}


def _first_crop(c):
    import re
    t = c.get("/planner").get_data(as_text=True)
    return re.search(r'<option value="([a-z_]+)"', t).group(1)


def _save(c, name="", crop=None):
    d = dict(PLAN); d["crop"] = crop or _first_crop(c); d["name"] = name
    return c.post("/planner/save", data=d, headers=H, follow_redirects=True)


def test_save_list_open_and_delete_a_plan(client):
    f = _user("f@x.co")
    r = _save(f, "My field")
    assert "Plan saved" in r.get_data(as_text=True) and "My field" in r.get_data(as_text=True)
    conn = A.get_db(); row = conn.execute("SELECT * FROM saved_plans").fetchone(); conn.close()
    assert row["area"] == 2 and "area=2" in row["query"]
    assert f.get("/planner?" + row["query"]).status_code == 200
    f.post("/planner/saved/%d/delete" % row["id"], headers=H)
    conn = A.get_db(); assert conn.execute("SELECT COUNT(*) FROM saved_plans").fetchone()[0] == 0; conn.close()


def test_saved_plans_are_private_and_cannot_be_deleted_by_others(client):
    a = _user("a@x.co"); b = _user("b@x.co")
    _save(a, "secret-plan-name")
    assert "secret-plan-name" not in b.get("/planner").get_data(as_text=True)
    conn = A.get_db(); pid = conn.execute("SELECT id FROM saved_plans").fetchone()["id"]; conn.close()
    b.post("/planner/saved/%d/delete" % pid, headers=H)
    conn = A.get_db(); assert conn.execute("SELECT COUNT(*) FROM saved_plans").fetchone()[0] == 1; conn.close()


def test_free_limit_then_pro_limit_and_pro_only_compare(client, monkeypatch):
    f = _user("f@x.co")
    for i in range(5):
        _save(f, "p%d" % i)
    conn = A.get_db(); assert conn.execute("SELECT COUNT(*) FROM saved_plans").fetchone()[0] == 3; conn.close()
    t = f.get("/planner").get_data(as_text=True)
    assert "Typical / acre" not in t and "compare saved plans" in t
    _make_pro("f@x.co")
    _save(f, "pro-one")
    conn = A.get_db(); assert conn.execute("SELECT COUNT(*) FROM saved_plans").fetchone()[0] == 4; conn.close()
    assert "Typical / acre" in f.get("/planner").get_data(as_text=True)


def test_a_bad_plan_is_not_saved_and_demo_cannot_save(client):
    f = _user("f@x.co")
    f.post("/planner/save", data={"crop": "nonsense", "area": "2"}, headers=H)
    f.post("/planner/save", data={"crop": _first_crop(f), "area": "-5"}, headers=H)
    conn = A.get_db(); assert conn.execute("SELECT COUNT(*) FROM saved_plans").fetchone()[0] == 0; conn.close()
    anon = A.app.test_client()
    assert anon.post("/planner/save", data=dict(PLAN), headers=H).status_code in (302, 401)


def test_save_requires_same_origin(client):
    f = _user("f@x.co")
    d = dict(PLAN); d["crop"] = _first_crop(f)
    r = f.post("/planner/save", data=d, headers={"Origin": "http://evil.example"})
    assert r.status_code in (400, 403)


def test_export_and_account_delete_include_saved_plans_and_requests(client):
    f = _user("f@x.co")
    _save(f, "keep-me"); _pay(f, ref="EXPORT1234")
    j = f.get("/account/export").get_data(as_text=True)
    assert "keep-me" in j and "pro_requests" in j and "EXPORT1234" not in j
    f.post("/profile", data={"action": "delete_account", "delete_password": PW, "delete_confirm": "DELETE"}, headers=H)
    conn = A.get_db(); n = conn.execute("SELECT COUNT(*) FROM saved_plans").fetchone()[0]; conn.close()
    assert n == 0


# ── stronger common-password rule ────────────────────────────────────────────
@pytest.mark.parametrize("pw", ["password1234", "Password12", "qwertyuiop99", "iloveyou99"])
def test_common_password_with_digits_is_refused(pw):
    assert A.weak_password_reason(pw)


def test_a_good_password_still_passes():
    assert not A.weak_password_reason(PW)
